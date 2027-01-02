# -*- coding: utf-8 -*-
"""mw_upload.py — P2 승인본 채널별 업로드(dry-run 기본) + 홍보 후속 트리거 (2026-12-18)

등대지기·벡터 '상품 쇼츠'(meta.publish_track='shop23') 전용 — 2026-12-19 대표님 지시 #58085·#58097
채널 설정은 mw_channel_config.py 를 참조한다.
  · 대표님 승인(mp4_reviews pending → approved) 게이트 그대로 → 승인 뒤 업로드 시
    publishAt = 매일 23:00 KST 의 가장 이른 빈 슬롯(하루 1편 · 이미 예약된 23:00 은 건너뜀, mw_publish.next_shop23_publish_at)
  · 대가성 고지: 설명란 첫 줄 문구 + 고정댓글(프로필 허브 ○○ 구역) — 12-17 3채널 맞춤 상품 쇼츠 기획
  · 홍보 후속 task 는 SNS 게재 제외 규칙, W1 체크인 슬롯은 publish-2300-shop

흐름
  mp4_reviews.status='approved' → upload_precheck(승인·해시·중복) → build_upload_payload(채널별)
  → upload_review: LAB_UPLOAD_MODE 기본 'dry' → 실제 YouTube API 호출 없이 payload 검증만 하고
    가짜 video id(`dry-run-…`)를 돌려준다. 'live' 는 YouTube Data API v3 OAuth 리프레시 토큰 필요(서버에 아직 없음).
  → promo_followup: 홍보팀(모아) 후속 task + W1 `schedule_runs` done 체크인(쇼핑 채널 공개 시각과 짝인
    promo-1000(쉼표의자리 10:00) / promo-1600(쉼표 직구템 16:00))

공개 예약(2026-12-19 확정 시간표 · worker/mw_publish.py)
  · live 업로드: privacyStatus='private' + status.publishAt=<채널 다음 공개 시각 UTC> → 유튜브가 예약 시각에 자동 공개
  · LAB_UPLOAD_PRIVACY 가 public/unlisted 로 명시된 경우(테스트)는 기존 즉시 공개 유지

연결: worker/mw_a1_followup.py (20초 주기) · worker/mw_youtube.upload_precheck · worker/mw_publish.py
"""
from __future__ import annotations

import json
from mw_channel_config import (CHANNEL_CONFIG, affiliate_disclosure, affiliate_platform, commerce_mode, resolve_hashtags, short_name,
                               nyun_affiliate_conf, nyun_affiliate_enabled, nyun_affiliate_link,
                               nyun_affiliate_tracking_id, nyun_description_disclosure, nyun_longform_conf,
                               nyun_pinned_comment)
import os
import re
import urllib.parse
from datetime import datetime, timedelta, timezone

from mw_core import KST, lit, log
from mw_publish import (SHOP23_PUBLISH_SLOT, SHOP23_TRACK, SHOP_PUBLISH_SLOTS, is_extra_schedule, is_shop23,
                        next_extra_publish_at, next_publish_at, next_shop23_publish_at,
                        next_shop_publish_at, to_publish_at_utc)

# 채널별 업로드 메타 (하위 호환 이름 유지)
CHANNEL_UPLOAD_META = CHANNEL_CONFIG


def _meta(channel: str) -> dict:
    return CHANNEL_UPLOAD_META.get(channel or "vector", CHANNEL_UPLOAD_META["vector"])


# ---------------------------------------------------------------- 2026-12-25 NY — 눈깜빡 전용 분기(다른 5채널 무관)
def is_longform_row(row: dict) -> bool:
    """롱폼 행인가 — 눈깜빡 전용. mp4_reviews.format='longform' (또는 meta.longform=true).
    2026-12-25 NY v1.2(뮤즈 TASK-206 필수 보완 1): channel=='nyunkkambbak' 게이트 — 다른 채널 행은 format='longform' 이어도 False."""
    r = row if isinstance(row, dict) else {}
    if str(r.get("channel") or "").strip() != "nyunkkambbak":
        return False
    if str(r.get("format") or "").strip().lower() == "longform":
        return True
    m = r.get("meta")
    return bool(isinstance(m, dict) and m.get("longform"))


def is_nyun_affiliate(row: dict) -> bool:
    """눈깜빡 글로벌 제휴 행 — 눈깜빡 채널 + BLINK_AFFILIATE_ENABLED(기본 ON). 다른 채널은 항상 False."""
    r = row if isinstance(row, dict) else {}
    if str(r.get("channel") or "").strip() != "nyunkkambbak":
        return False
    return nyun_affiliate_enabled()


def nyun_link_of(row: dict) -> str:
    """눈깜빡 제휴 링크 — meta.link(발급·저장된 제휴 링크) 우선, 없으면 기본 blinked 링크(Infinity Cube)."""
    m = (row or {}).get("meta")
    link = str((m if isinstance(m, dict) else {}).get("link") or "").strip()
    if link:
        return link
    return nyun_affiliate_link() if is_nyun_affiliate(row) else ""


def _jsonb(value) -> str:
    return lit(json.dumps(value, ensure_ascii=False, default=str)) + "::jsonb"


# ---------------------------------------------------------------- 등대·벡터 상품 쇼츠(23:00 트랙) 도우미
SHOP23_DISCLOSURE = ("이 영상은 쿠팡 파트너스·알리익스프레스 어필리에이트 활동의 일환으로, "
                     "구매 발생 시 일정액의 수수료를 받습니다.")
SHOP23_ZONE = {"lighthouse": "등대지기", "vector": "벡터 라이더 랩"}


def _shop23_reserved_publish(db, exclude_id: str = "") -> list[str]:
    """이미 예약된 shop23 publish_at 목록 — 하루 1편 순차 배정에 쓴다."""
    sql = ("select coalesce(meta->>'publish_at','') as publish_at from public.mp4_reviews "
           "where coalesce(meta->>'publish_track','') = " + lit(SHOP23_TRACK) + " "
           "and coalesce(upload_status,'') not in ('', 'failed') "
           "and coalesce(meta->>'publish_at','') <> ''")
    if exclude_id:
        sql += " and id::text <> " + lit(str(exclude_id))
    rows = db.q(sql)
    out: list[str] = []
    if isinstance(rows, list):
        for r in rows:
            val = str((r or {}).get("publish_at") or "").strip() if isinstance(r, dict) else ""
            if val:
                out.append(val)
    return out


def _shop_reserved_publish(db, channel: str, exclude_id: str = "", now=None) -> list[str]:
    """이미 예약된 같은 채널 공개 시각(meta.publish_at) — 쇼핑 공개 슬롯 간격(최소 6시간) 배정에 쓴다.
    목표 계산(made_counts)과 같은 기준: status pending/approved 만 · upload_status not in ('','failed','skipped') ·
    최근 2일 안의 예약만(지난 날짜 값이 섞여도 무해)."""
    sql = ("select coalesce(meta->>'publish_at','') as publish_at from public.mp4_reviews "
           "where channel = " + lit(str(channel or "")) + " "
           "and status in ('pending','approved') "
           "and coalesce(upload_status,'') not in ('', 'failed', 'skipped') "
           "and coalesce(meta->>'publish_at','') <> ''")
    if exclude_id:
        sql += " and id::text <> " + lit(str(exclude_id))
    rows = db.q(sql)
    cutoff = (now or datetime.now(KST)) - timedelta(days=2)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=KST)
    out: list[str] = []
    if isinstance(rows, list):
        for r in rows:
            val = str((r or {}).get("publish_at") or "").strip() if isinstance(r, dict) else ""
            if not val:
                continue
            try:
                dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=KST)
                if dt.astimezone(KST) < cutoff.astimezone(KST):
                    continue
            except ValueError:
                pass
            out.append(val)
    return out


def publish_target_at(db, row: dict, now=None):
    """업로드 시 예약 공개 시각(KST datetime) — shop23 은 매일 23:00 빈 슬롯 순차,
    쇼핑 2채널(comma·commafinds)은 채널 공개 시각표(같은 날 2편 최소 6시간 간격 · mw_publish.SHOP_PUBLISH_SLOTS),
    그 외는 지금부터 30분 뒤(+30분) 예약 공개."""
    if is_shop23(row):
        return next_shop23_publish_at(now=now, reserved=_shop23_reserved_publish(db, str(row.get("id") or "")))
    ch = str(row.get("channel") or "").strip()
    if ch in SHOP_PUBLISH_SLOTS:
        slot = next_shop_publish_at(ch, now=now,
                                    reserved=_shop_reserved_publish(db, ch, str(row.get("id") or ""), now=now))
        if slot:
            return slot
    # 2026-12-22 SC-AB: 전 채널 업로드 완료 시점 기준 +30분 예약공개(shop23 23:00 예외는 위에서 먼저 처리)
    return next_extra_publish_at(now=now)


# ---------------------------------------------------------------- 채널별 업로드 파라미터
def build_upload_payload(row: dict) -> dict:
    """mp4_reviews 행 → YouTube Data API videos.insert 요청 본문(snippet/status) 초안."""
    ch = row.get("channel") or "vector"
    meta = _meta(ch)
    up = meta["upload"]
    shop23 = is_shop23(row)
    longform = is_longform_row(row)
    nyun = is_nyun_affiliate(row)
    lf = nyun_longform_conf() if longform else {}
    title = str(row.get("title") or "").strip()[:100]
    link = str(((row.get("meta") or {}) or {}).get("link") or "").strip()
    if nyun and not link:
        link = nyun_affiliate_link()
    if longform:
        # 2026-12-25 NY(B): 롱폼 — #shorts 해시태그·shorts 태그 없음 · 챕터 블록 · 영어 전용 문구
        hashtags = " ".join(lf.get("hashtags") or [])
        tags = list(lf.get("tags") or [])
        n_clips = len(((row.get("meta") or {}) or {}).get("clips") or []) or 15
        desc_lines = [title, "", str(lf.get("desc_intro") or "").format(n=n_clips)]
    else:
        # 2027-01-02 YR — 해시태그 연도 자동화: 채널 설정의 연도 토큰('#{년}년')을 KST 현재 연도로 바꿔 싣는다
        _tags_resolved = resolve_hashtags(meta["hashtags"])
        hashtags = " ".join(_tags_resolved)
        tags = list(resolve_hashtags(meta.get("tags") or meta["hashtags"]))
        desc_lines = [title, "", up["tagline"].format(name=meta["name"])]
    if link:
        desc_lines.append(up["link_prefix"] + link)
    if longform:
        chapters = [str(x).strip() for x in (((row.get("meta") or {}) or {}).get("chapters") or []) if str(x).strip()]
        if chapters:
            desc_lines.append("")
            desc_lines += chapters
        desc_lines += ["", str(lf.get("desc_outro") or "")]
    if meta["shopping"] or shop23:
        desc_lines.append(up["resale_note"] if is_resale_row(row) else up["shopping_note"])
    if shop23:
        # 12-17 기획 — 대가성 고지 3중 중 '설명란 첫 줄'(공정위 지침: 제목/첫 부분 표시)
        desc_lines = [SHOP23_DISCLOSURE, ""] + desc_lines
    elif nyun:
        # 2026-12-25 NY(A): 눈깜빡 글로벌 제휴 — 설명란 첫 줄 영문 제휴 고지(공정위 제목·첫 부분 표시)
        desc_lines = [nyun_description_disclosure(), ""] + desc_lines
    elif is_cabinet_affiliate(row):
        # 2026-12-24 CF: 캐비넷 제휴 상품(국내·직구) — 공정위 '제목 또는 첫 부분' 표기에 따라 설명란 첫 줄에 경제적 이해관계 고지
        desc_lines = [affiliate_disclosure(link), ""] + desc_lines
    if (meta["shopping"] or shop23) and product_origin(row):
        # 2026-12-25 SHP — 원산지(고시 정보): 실제 값이 있을 때만 그대로 싣는다(빈 값은 문구 없음)
        desc_lines.append("원산지: " + product_origin(row))
    # 2026-12-19: 장면 사진 라이선스 표기(CC BY/BY-SA 등은 저작자·라이선스 명시) — meta.images[].credit
    credits: list[str] = []
    for item in ((row.get("meta") or {}) or {}).get("images") or []:
        credit = str((item or {}).get("credit") or "").strip()
        if credit and credit not in credits:
            credits.append(credit)
    if credits:
        desc_lines.append(up["credits_prefix"] + " / ".join(credits)[:600])
    desc_lines += ["", (str(lf.get("ai_notice") or up["ai_notice"]) if longform else up["ai_notice"]), hashtags]
    description = "\n".join(desc_lines)[:5000]
    lang = meta.get("language") or "ko"
    return {
        "snippet": {
            "title": title or meta["name"],
            "description": description,
            "tags": tags,
            "categoryId": meta["category_id"],
            "defaultLanguage": lang,
            "defaultAudioLanguage": lang,
        },
        "status": {
            "privacyStatus": "private",          # 2026-12-19 확정 시간표: private + publishAt 예약 공개(mw_publish)
            "madeForKids": False,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,      # AI 고지 ON (6채널 공통)
        },
    }


HANGUL_RE = re.compile(r"[\uac00-\ud7a3\u3130-\u318f]")


def validate_payload(payload: dict, english: bool = False) -> list[str]:
    errors = []
    snippet = payload.get("snippet") or {}
    title = str(snippet.get("title") or "")
    if not title.strip():
        errors.append("제목 없음")
    if len(title) > 100:
        errors.append("제목 100자 초과")
    if len(str(snippet.get("description") or "")) > 5000:
        errors.append("설명 5000자 초과")
    if len(",".join(snippet.get("tags") or [])) > 500:
        errors.append("태그 500자 초과")
    if not snippet.get("categoryId"):
        errors.append("categoryId 없음")
    if english:
        tags = snippet.get("tags") or []
        texts = [title, str(snippet.get("description") or "")]
        texts += [str(tag) for tag in tags] if isinstance(tags, (list, tuple)) else [str(tags)]
        if any(HANGUL_RE.search(text) for text in texts):
            errors.append("영어 전용 채널 메타데이터에 한글이 남아 있습니다")
    return errors


def _cabinet_mode_of(row: dict) -> str:
    """행의 캐비넷 상품 기준 — 제작 시점 스냅샷(meta.cabinet.detail.commerce_mode) 우선, 없으면 지금 스위치."""
    r = row if isinstance(row, dict) else {}
    m = r.get("meta")
    m = m if isinstance(m, dict) else {}
    cab = m.get("cabinet")
    detail = cab.get("detail") if isinstance(cab, dict) else None
    raw = detail.get("commerce_mode") if isinstance(detail, dict) else ""
    snap = str(raw or "").strip().lower()
    return snap or commerce_mode()


def is_resale_row(row: dict) -> bool:
    """사입(캐비넷 국내 · comma · 사입 모드) 상품 — 제휴(대가성 고지) 문구를 쓰지 않는다.

    2026-12-24 CF: COMMERCE_MODE=affiliate 면 캐비넷 국내도 제휴다(스냅샷이 있으면 그 값 우선).
    """
    r = row if isinstance(row, dict) else {}
    m = r.get("meta")
    m = m if isinstance(m, dict) else {}
    cab = m.get("cabinet")
    if str(r.get("channel") or "").strip() != "comma" or not isinstance(cab, dict) or not cab:
        return False
    return _cabinet_mode_of(row) != "affiliate"


def is_cabinet_affiliate(row: dict) -> bool:
    """캐비넷 제휴 상품 행(국내·직구) — 설명란 첫 줄·고정댓글에 제휴 고지 문구를 붙인다."""
    r = row if isinstance(row, dict) else {}
    m = r.get("meta")
    m = m if isinstance(m, dict) else {}
    cab = m.get("cabinet")
    return isinstance(cab, dict) and bool(cab) and not is_resale_row(row)


def _upload_is_live() -> bool:
    """2026-12-24 AL(발급 시점 이동): 실제 업로드(live)인가 — dry-run 검증에서는 발급·가드를 하지 않는다."""
    return (os.environ.get("LAB_UPLOAD_MODE") or "dry").strip().lower() == "live"


def _affiliate_switch_on(platform: str = "") -> bool:
    """2026-12-24 AL(몰별 스위치 분리): 그 몰의 자동 발급 스위치 — mw_affiliate_link 없이 env 만으로 판정한다.
    link_mode 와 같은 우선순위 — 플랫폼별 env(AFFILIATE_ALIEXPRESS_MODE·AFFILIATE_COUPANG_MODE)가 있으면
    그 값(오타 = off), 없으면 전체 AFFILIATE_LINK_MODE. platform 이 지원 몰이 아니면 전체 스위치."""
    if platform in ("aliexpress", "coupang"):
        key = "AFFILIATE_ALIEXPRESS_MODE" if platform == "aliexpress" else "AFFILIATE_COUPANG_MODE"
        per = str(os.environ.get(key, "") or "").strip().lower()
        if per:
            return per in ("browser", "api")
    return str(os.environ.get("AFFILIATE_LINK_MODE", "") or "").strip().lower() in ("browser", "api")


def _any_affiliate_switch_on() -> bool:
    """어느 몰이든 자동 발급 스위치가 하나라도 켜져 있는가(링크가 비었거나 지원 밖 몰일 때 판정)."""
    return any(_affiliate_switch_on(p) for p in ("aliexpress", "coupang"))


# ---------------------------------------------------------------- 수익화 전용 소싱 원칙 (2026-12-25 SHP)
# 국내(쉼표의자리) = 쿠팡(coupang.com → link.coupang.com) · 직구(쉼표 직구템) = 알리익스프레스(aliexpress.com → s.click.aliexpress.com)
# 구매 링크(meta.link)는 그 채널의 제휴 몰 링크만 허용한다 — 비제휴 네이버 단독 링크 등은 출고(checkout)·업로드 전에 차단.
# 사진은 같은 브랜드·모델·옵션이면 다른 쇼핑몰 교차 출처를 허용한다(이 가드는 구매 링크만 본다 · 사진은 보지 않는다).
MONETIZE_PLATFORM = {"comma": "coupang", "commafinds": "aliexpress"}
MONETIZE_LABEL = {"coupang": "쿠팡", "aliexpress": "알리익스프레스"}


def _link_host(link: str) -> str:
    try:
        return (urllib.parse.urlsplit(str(link or "").strip()).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def _host_on(host: str, domain: str) -> bool:
    h, d = str(host or "").strip("."), str(domain or "").strip(".")
    return bool(h and d) and (h == d or h.endswith("." + d))


def monetize_guard_active(channel: str) -> bool:
    """이 채널에 수익화 링크 가드를 적용하는가 — 직구(commafinds)는 항상, 국내(comma)는 제휴 모드(COMMERCE_MODE=affiliate)일 때."""
    ch = str(channel or "").strip()
    if ch == "commafinds":
        return True
    if ch != "comma":
        return False
    return commerce_mode() == "affiliate"


def monetizable_link_reason(channel: str, link: str) -> str:
    """구매 링크가 그 채널의 수익화(제휴) 몰 링크인가 — 통과면 "", 아니면 차단 사유."""
    ch = str(channel or "").strip()
    want = MONETIZE_PLATFORM.get(ch)
    if not want:
        return ""
    who = "국내(쉼표의자리)" if ch == "comma" else "직구(쉼표 직구템)"
    raw = str(link or "").strip()
    host = _link_host(raw)
    if not raw or not host:
        return f"수익화 링크 없음 — {who}는 {MONETIZE_LABEL[want]} 구매 링크만 허용"
    if want == "coupang" and _host_on(host, "coupang.com"):
        return ""
    if want == "aliexpress" and (_host_on(host, "aliexpress.com") or _host_on(host, "aliexpress.us")):
        return ""
    return f"수익화 링크 아님 — {who}는 {MONETIZE_LABEL[want]} 구매 링크만 허용(현재 {host[:60]})"


# 2026-12-25 SHP — 원산지(고시 정보): 캐비넷 상품 정보에 실제 원산지가 있을 때만 설명란·고정댓글에 그대로 전달한다.
# 빈 값('상단 미'·'확인 필요' 등)은 문구를 만들지 않는다('원산지는 별도 표기되지 않았습니다' 같은 추측 문구 금지).
ORIGIN_EMPTY_MARKERS = ("확인 필요", "미표시", "미표기", "상단 미", "미확인", "별도 표기", "표기 없음", "없음")


def public_origin(value) -> str:
    """원산지 표기 정제 — 실제 원산지(중국·국내산 등)만 통과, 미확인·빈 값은 ''(mw_a1_producer.public_origin 과 같은 규칙)."""
    s = str(value or "").strip()
    if not s or any(m in s for m in ORIGIN_EMPTY_MARKERS):
        return ""
    return s[:40]


def product_origin(row: dict) -> str:
    """mp4_reviews 행(meta.cabinet 스냅샷) → 실제 원산지(없으면 '')."""
    m = (row or {}).get("meta")
    m = m if isinstance(m, dict) else {}
    cab = m.get("cabinet")
    cab = cab if isinstance(cab, dict) else {}
    detail = cab.get("detail")
    detail = detail if isinstance(detail, dict) else {}
    pi = detail.get("product_info")
    pi = pi if isinstance(pi, dict) else {}
    return public_origin(detail.get("origin")) or public_origin(pi.get("origin"))   # 정제 후 빈 값이면 다음 후보로('상단 미' 여도 product_info 에 실제 값이 있으면 쓴다)


def monetizable_link_guard(row: dict) -> str:
    """캐비넷 제휴 행(국내·직구)의 구매 링크가 수익화 몰 링크인지 — 아니면 사유 반환(업로드 안전 중단)."""
    if not is_cabinet_affiliate(row):
        return ""
    ch = str((row or {}).get("channel") or "").strip()
    if not monetize_guard_active(ch):
        return ""
    m = (row or {}).get("meta")
    link = str((m if isinstance(m, dict) else {}).get("link") or "").strip()
    return monetizable_link_reason(ch, link)


def affiliate_link_guard(row: dict, upload_validation: bool = False) -> str:
    """2026-12-24 AL: 캐비넷 제휴 행인데 링크가 제휴 추적 링크가 아니면 사유 반환(안전 중단).

    원본 비제휴 URL로는 게시하지 않는다(수수료 0 + 제휴 표시와 실제가 어긋남).
    · 스위치가 꺼져 있으면 기존 동작 그대로 빈 문자열.
    · v1.3(뮤즈 TASK-123): 스위치 ON 인데 mw_affiliate_link 를 못 불러오면 통과시키지 않고 사유를 돌려준다.
    · 2026-12-24 AL(몰별 스위치 분리): 그 행의 링크 몰(알리·쿠팡) 자동 발급이 켜져 있을 때만 제휴 링크를 요구한다.
      꺼진 몰(예: 알리만 api — 쿠팡은 승인 전)은 현행 유지 — 원본 URL 그대로 통과.
    · 2026-12-24 AL(발급 시점 이동): 발급은 live 업로드 직전(ensure_affiliate_link)에만 하므로 upload_review 의
      dry-run payload 검증(upload_validation=True)은 가드도 요구하지 않는다(원본 URL 그대로 검증만).
    · 2026-12-24 AL v1.2(고정댓글 경로 분리 · 뮤즈 TASK-144 필수 보완): 가드 완화는 upload_review dry-run 검증에만
      한정한다. 고정댓글(post_due_pinned_comments) 등 나머지 경로(upload_validation=False)는 모드와 무관하게 제휴 링크를
      요구한다 — live 업로드 뒤 환경이 dry 로 바뀌어도 원본 비제휴 URL 이 고정댓글로 게시되지 않는다.
    """
    if not is_cabinet_affiliate(row) and not is_nyun_affiliate(row):
        return ""
    if upload_validation and not _upload_is_live():
        return ""                        # upload_review dry-run 검증만 — 발급(live 전용)을 하지 않으므로 가드도 요구하지 않는다
    if is_nyun_affiliate(row):
        # 2026-12-25 NY(A): 눈깜빡 — 기본 blinked 링크(meta.link 또는 BLINK_AFFILIATE_URL)가 제휴 링크인지 확인
        link0 = nyun_link_of(row)
        if not link0:
            return "제휴 링크 없음 — 원본 비제휴 URL 게시 금지(안전 중단)"
        try:
            from mw_affiliate_link import is_affiliate_link
        except Exception:  # noqa: BLE001
            return "제휴 링크 모듈 로드 실패 — 원본 비제휴 URL 게시 금지(안전 중단)"
        if not is_affiliate_link(link0):
            return "제휴 링크 발급 미확인 — 원본 비제휴 URL 게시 금지(안전 중단): " + link0[:140]
        return ""
    m = (row or {}).get("meta")
    link = str((m if isinstance(m, dict) else {}).get("link") or "").strip()
    platform = affiliate_platform(link) if link else ""
    known = platform in ("aliexpress", "coupang")
    switch_on = _affiliate_switch_on(platform) if known else _any_affiliate_switch_on()
    try:
        from mw_affiliate_link import affiliate_link_enabled, is_affiliate_link, platform_enabled
    except Exception:  # noqa: BLE001
        if switch_on:
            return "제휴 링크 모듈 로드 실패 — 원본 비제휴 URL 게시 금지(안전 중단)"
        return ""
    enabled = platform_enabled(platform) if known else bool(affiliate_link_enabled())
    if not enabled:
        return ""
    if not link:
        return "제휴 링크 없음 — 원본 비제휴 URL 게시 금지(안전 중단)"
    if not is_affiliate_link(link):
        return "제휴 링크 발급 미확인 — 원본 비제휴 URL 게시 금지(안전 중단): " + link[:140]
    return ""


def ensure_affiliate_link(db, row: dict):
    """2026-12-24 AL(발급 시점 이동): 업로드 직전 제휴 링크 발급 — 캐비넷 제휴 행의 원본 판매처 주소를
    제휴 추적 링크로 바꿔 mp4_reviews.meta.link 에 저장한다(출고 시점 호출 없음 → MP4 실패·반려분 호출 0).
    live 업로드(LAB_UPLOAD_MODE=live)에서만 발급한다 — dry-run 검증은 API 호출·DB 변경 없이 그대로 통과.

    반환: None = 통과(발급 성공 · 대상 아님 · 이미 제휴 링크 · 그 몰 스위치 off · dry-run — 현행 유지)
          {"ok": False, "skip": True, "reason": 사유} = 발급·저장 실패 → 호출부(mw_a1_followup._run_approved)가
          기존 안전 가드 그대로 upload_status='skipped' + 알림으로 중단한다.
    성공하면 meta.link 를 제휴 링크로 UPDATE 하고 row["meta"] 도 바꾼다(같은 행을 이어 쓰는 설명란·홍보 후속).
    """
    if is_nyun_affiliate(row):
        # 2026-12-25 NY(A): 눈깜빡 — 기본 blinked 링크를 meta.link 에 확정 저장(이미 제휴 링크면 API 호출 0).
        #   meta.link 가 일반 판매처 URL 이면 blinked 트래킹ID 로 제휴 링크를 발급(resolve)한다.
        if not _upload_is_live():
            return None
        m0 = (row or {}).get("meta")
        meta0 = dict(m0) if isinstance(m0, dict) else {}
        cur = str(meta0.get("link") or "").strip()
        link0 = cur or nyun_affiliate_link()
        if not link0:
            return {"ok": False, "skip": True,
                    "reason": "눈깜빡 제휴 링크 없음 — BLINK_AFFILIATE_URL 확인 · 원본 비제휴 URL 게시 금지(안전 중단)"}
        try:
            from mw_affiliate_link import is_affiliate_link, resolve
        except Exception:  # noqa: BLE001
            return {"ok": False, "skip": True,
                    "reason": "제휴 링크 모듈 로드 실패 — 원본 비제휴 URL 게시 금지(안전 중단)"}
        out = link0
        method = "existing" if cur else "config"
        if not is_affiliate_link(link0):
            try:
                res = resolve(link0, channel="nyunkkambbak", db=db, tracking_id=nyun_affiliate_tracking_id())
            except Exception as error:  # noqa: BLE001
                res = {"ok": False, "reason": "resolve_error:" + type(error).__name__}
            out = str((res or {}).get("affiliate_url") or "").strip() if (res or {}).get("ok") else ""
            method = str((res or {}).get("method") or "")
            if not (res or {}).get("ok") or not is_affiliate_link(out):
                return {"ok": False, "skip": True,
                        "reason": "눈깜빡 제휴 링크 발급 실패 — " + str((res or {}).get("reason") or "unknown")[:120]
                                  + " · 원본 비제휴 URL 게시 금지(안전 중단)"}
        if cur == out and cur:
            return None
        upd = {"link": out, "affiliate_issue": {"platform": "aliexpress", "method": method,
                                                "source_url": str(nyun_affiliate_conf().get("source_url") or "")[:300]}}
        try:
            db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                 + _jsonb(upd) + " where id = " + lit(str(row.get("id") or "")) + "::uuid")
        except Exception as error:  # noqa: BLE001
            log("WARN", f"눈깜빡 제휴 링크 저장 실패(업로드 직전) {str(row.get('id') or '')[:8]} — "
                        f"{type(error).__name__}: {str(error)[:120]}")
            return {"ok": False, "skip": True,
                    "reason": "제휴 링크 저장 실패 — " + type(error).__name__ + " · 원본 비제휴 URL 게시 금지(안전 중단)"}
        meta0["link"] = out
        meta0["affiliate_issue"] = upd["affiliate_issue"]
        row["meta"] = meta0
        log("INFO", f"눈깜빡 제휴 링크 확정(업로드 직전) {str(row.get('id') or '')[:8]} — blinked · {out[:80]}")
        return None
    if not is_cabinet_affiliate(row):
        return None
    if not _upload_is_live():
        return None                      # dry-run 검증 — 실 API 호출·DB UPDATE 0 (발급은 live 전용)
    m = (row or {}).get("meta")
    meta = dict(m) if isinstance(m, dict) else {}
    link = str(meta.get("link") or "").strip()
    if not link:
        return None                      # 링크 없음은 기존 affiliate_link_guard 가 막는다
    platform = affiliate_platform(link)
    if platform not in ("aliexpress", "coupang"):
        return None                      # 지원 밖 판매처 — 기존 가드 규칙(스위치 ON 이면 차단)에 맡긴다
    switch_on = _affiliate_switch_on(platform)
    try:
        from mw_affiliate_link import is_affiliate_link, platform_enabled, resolve
    except Exception:  # noqa: BLE001
        if switch_on:
            return {"ok": False, "skip": True,
                    "reason": "제휴 링크 모듈 로드 실패 — 원본 비제휴 URL 게시 금지(안전 중단)"}
        return None
    if is_affiliate_link(link):
        return None                      # 이미 제휴 링크(기발급·수동 등록) — 그대로
    if not platform_enabled(platform):
        return None                      # 그 몰 스위치 off — 현행 유지(원본 URL 그대로, 발급 호출 0)
    try:
        res = resolve(link, channel=str(row.get("channel") or ""), db=db)
    except Exception as error:  # noqa: BLE001
        res = {"ok": False, "reason": "resolve_error:" + type(error).__name__}
    if not isinstance(res, dict):
        res = {"ok": False, "reason": "resolver_bad_result"}
    out = str(res.get("affiliate_url") or "").strip() if res.get("ok") else ""
    if res.get("ok") and is_affiliate_link(out):
        upd = {"link": out,
               "affiliate_issue": {"platform": platform, "method": str(res.get("method") or ""),
                                   "source_url": link[:300]}}
        try:
            db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                 + _jsonb(upd) + " where id = " + lit(str(row.get("id") or "")) + "::uuid")
        except Exception as error:  # noqa: BLE001 - DB 저장 실패 → 기존 안전 가드와 같은 skip 경로로 반환
            log("WARN", f"제휴 링크 저장 실패(업로드 직전) {str(row.get('id') or '')[:8]} — "
                        f"{type(error).__name__}: {str(error)[:120]}")
            return {"ok": False, "skip": True,
                    "reason": "제휴 링크 저장 실패 — " + type(error).__name__
                              + " · 원본 비제휴 URL 게시 금지(안전 중단)"}
        meta["link"] = out
        meta["affiliate_issue"] = upd["affiliate_issue"]
        row["meta"] = meta
        log("INFO", f"제휴 링크 발급(업로드 직전) {str(row.get('id') or '')[:8]} — {platform} · "
                    f"{str(res.get('method') or '')} · {out[:80]}")
        return None
    if res.get("skipped"):
        return None                      # mode_off — 발급 대상 아님(현행 유지: 원본 URL 그대로)
    reason = str(res.get("reason") or "unknown")[:160]
    log("WARN", f"제휴 링크 발급 실패(업로드 직전) {str(row.get('id') or '')[:8]} — {platform} · {reason}")
    return {"ok": False, "skip": True,
            "reason": "제휴 링크 발급 실패 — " + reason + " · 원본 비제휴 URL 게시 금지(안전 중단)"}


def build_pinned_comment(row: dict) -> str:
    """업로드 후 홍보팀이 고정댓글로 달 초안."""
    if is_nyun_affiliate(row) and not is_longform_row(row):
        # 2026-12-25 NY(A): 눈깜빡 — 검증된 Link in bio 문안 그대로(생 URL 없음 · LLM 카피라이터 미호출)
        return nyun_pinned_comment()
    meta = _meta(row.get("channel"))
    title = str(row.get("title") or "").strip()
    link = str(((row.get("meta") or {}) or {}).get("link") or "").strip()
    if is_shop23(row):
        # 12-17 기획 대가성 고지 3중 중 '고정댓글' — 프로필 허브 ○○ 구역 안내
        tail = meta["pinned"]["shop23_tail"].format(zone=meta["name"])
    elif meta["shopping"]:
        tail = meta["pinned"]["resale_tail"] if is_resale_row(row) else meta["pinned"]["shopping_tail"]
    else:
        tail = meta["pinned"]["info_tail"]
    if is_longform_row(row):
        # 2026-12-25 NY(B): 롱폼 — 챕터 안내 한 줄(영문 전용)
        tail = str(nyun_longform_conf().get("pinned_tail") or "").strip() or tail
    disclosure = ("\n" + affiliate_disclosure(link)) if (meta["shopping"] and is_cabinet_affiliate(row)) else ""
    origin_line = ("\n원산지: " + product_origin(row)) if (meta["shopping"] and product_origin(row)) else ""
    return f"📌 {title}\n{tail}{origin_line}{disclosure}" + (f"\n{link}" if link else "")


def build_pinned_for_upload(row: dict) -> tuple[str, str]:
    """고정댓글 문구 — 홍보팀 카피라이터(mw_sns: Groq→Gemini) 작성, 실패·부적합 시 기본 템플릿 폴백. (문구, 라벨)"""
    template = build_pinned_comment(row)
    if bool((row.get("meta") or {}).get("news_issue")):
        return template, "template"   # 2026-12-24 N7 — 뉴스 경로는 카피라이터 LLM 금지(제목 + 출처 링크 고정 템플릿)
    if is_nyun_affiliate(row) or is_longform_row(row):
        return template, "template"   # 2026-12-25 NY — 눈깜빡 제휴·롱폼은 검증 문안 그대로(LLM 카피라이터 미호출)
    meta = _meta(row.get("channel"))
    meta_d = row.get("meta") or {}
    data = {"channel": str(row.get("channel") or ""), "channel_name": meta.get("name") or "",
            "title": str(row.get("title") or ""),
            "summary": str(meta_d.get("memo") or meta_d.get("topic") or meta_d.get("summary") or ""),
            "link": str(meta_d.get("link") or ""), "shop23": is_shop23(row), "resale": is_resale_row(row),
            "origin": product_origin(row)}
    try:
        from mw_sns import generate_pinned_comment
        res = generate_pinned_comment(data, template)
        return str(res.get("text") or template), str(res.get("model") or "template")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"고정댓글 카피 생성 실패 — 템플릿 폴백: {str(error)[:140]}")
        return template, "template"


def _task_rows(db, sql: str) -> list:
    """db.q 결과(list[dict] 또는 json_agg 한 행)를 행 목록으로 꺼낸다."""
    data = db.q(sql)
    if isinstance(data, list) and data and isinstance(data[0], dict) and "rows" in data[0] and set(data[0].keys()) <= {"rows"}:
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return data if isinstance(data, list) else []


def _utc_dt(text: str):
    raw = str(text or "").strip().replace(" ", "T").replace("Z", "+00:00")
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


PINNED_DONE_NOTE = "고정댓글 게시 완료"


def record_dyn_promo_done(db, review_id: str, video_id: str, comment_id: str,
                          link_url: str, pinned_at: str = "", run_date: str = "") -> str:
    """2026-12-22: 고정댓글 게시 완료 → dyn-promo-<rid8> 슬롯 schedule_runs done(🟢) 1행 (멱등 upsert).

    schedule_runs 는 unique(slot_key, run_date, attempt) — 이미 있으면 ON CONFLICT DO UPDATE 로 갱신한다.
    run_date 는 게시 완료 시점의 KST 날짜(= 고정댓글 예약 시각 = 공개 시각 +1분 = dyn-promo 슬롯의 once_date).
    반환: 기록한 slot_key (review_id 없으면 "").
    """
    rid = str(review_id or "")
    rid8 = rid[:8]
    if not rid8:
        return ""
    slot_key = "dyn-promo-" + rid8
    rdate = str(run_date or "")[:10] or datetime.now(KST).date().isoformat()
    ev = {"youtube_id": str(video_id or ""), "comment_id": str(comment_id or ""),
          "mp4_review_id": rid, "pinned_at": str(pinned_at or "")}
    sql = (
        "insert into public.schedule_runs "
        "(slot_key, run_date, attempt, status, started_at, finished_at, note, link_url, "
        " evidence, source, tries, next_retry_at, updated_at) values ("
        + lit(slot_key) + ", " + lit(rdate) + "::date, 1, 'done', now(), now(), "
        + lit(PINNED_DONE_NOTE) + ", " + lit(str(link_url or "")[:500]) + ", "
        + _jsonb(ev) + ", 'cron', 1, null, now()) "
        "on conflict (slot_key, run_date, attempt) do update set "
        "status = 'done', started_at = coalesce(public.schedule_runs.started_at, now()), "
        "finished_at = now(), note = excluded.note, link_url = excluded.link_url, "
        "evidence = coalesce(public.schedule_runs.evidence, '{}'::jsonb) || excluded.evidence, "
        "updated_at = now(), next_retry_at = null"
    )
    db.q(sql)
    return slot_key


def post_due_pinned_comments(db) -> int:
    """고정댓글 게시 — 6채널 공통 publish_at +1분(즉시 공개면 업로드 완료 +1분)에 홍보팀 카피라이터가 작성·등록 (2026-12-19).

    upload_review() 는 업로드 시점에 댓글을 달지 않고 meta.pinned_pending=true·pinned_due_at 을 남긴다.
    mw_a1_followup.tick_followup 이 매 tick(≈20초) 이 함수를 불러 due 가 지난 것을 카피 작성 후 insert_comment 한다.
    실패 시 meta.pinned_status='failed'·pinned_error·pinned_attempts+1 (3회까지 재시도, 그 뒤 중단).
    """
    try:
        from mw_youtube_oauth import account_for_channel, get_access_token, insert_comment
    except Exception as error:  # noqa: BLE001
        log("WARN", f"고정댓글 예약 등록 — oauth 모듈 없음: {str(error)[:120]}")
        return 0
    rows = _task_rows(db, "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                          " select id::text as id, channel, coalesce(format,'shorts') as format, title, slot_key, upload_video_id,"
                          "        coalesce(upload_url,'') as upload_url, coalesce(meta,'{}'::jsonb) as meta"
                          " from public.mp4_reviews"
                          " where upload_status = 'uploaded' and coalesce(meta->>'pinned_pending','') = 'true'"
                          "   and coalesce(meta->>'comment_id','') = ''"
                          "   and coalesce(meta->'link_waiting'->>'status','') <> 'waiting'"   # 2026-12-28 CML — 내수 제휴 링크 대기 중에는 달지 않는다
                          " order by uploaded_at limit 5) x")
    now = datetime.now(KST)
    now_utc = now.astimezone(timezone.utc)
    done = 0
    for row in rows or []:
        meta = row.get("meta") or {}
        lw_meta = meta.get("link_waiting") if isinstance(meta.get("link_waiting"), dict) else {}
        if str(lw_meta.get("status") or "") == "waiting":
            continue        # 2026-12-28 CML — 내수 제휴 링크 대기(루다 호출) 중에는 고정댓글을 달지 않는다
        attempts = int(meta.get("pinned_attempts") or 0)
        if attempts >= 3:
            continue
        due = _utc_dt(meta.get("pinned_due_at"))
        if due is None and meta.get("publish_at_utc"):
            due = _utc_dt(meta.get("publish_at_utc")) + timedelta(seconds=60)
        if due is None:
            continue
        if now_utc < due:
            continue        # 게시 시각 +1분 전에는 아직 달지 않는다
        video_id = str(row.get("upload_video_id") or "")
        ch = str(row.get("channel") or "")
        if not video_id:
            continue
        guard = affiliate_link_guard(row)   # 2026-12-24 AL: 제휴 링크가 아니면 고정댓글도 달지 않는다
        if guard:
            db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                 + _jsonb({"pinned_status": "blocked", "pinned_pending": False, "pinned_error": guard[:200]})
                 + " where id = " + lit(str(row.get("id") or "")) + "::uuid")
            log("WARN", f"고정댓글 안전 중단 {video_id} — {guard[:120]}")
            continue
        # 이 시점에 홍보팀 카피라이터가 고정댓글 문구를 쓴다(실패 시 기본 템플릿 폴백)
        pinned, pinned_model = build_pinned_for_upload(row)
        if bool(_meta(ch).get("english")) and HANGUL_RE.search(pinned):
            pinned, pinned_model = build_pinned_comment(row), "template"
        account = account_for_channel(ch)
        if not account:
            continue
        try:
            access = get_access_token(account, channel=ch)
            comment_id = insert_comment(access, video_id, pinned)
        except Exception as error:  # noqa: BLE001 - 다음 tick 에 다시 시도(최대 3회)
            n_att = attempts + 1
            upd = {"pinned_status": "failed", "pinned_error": str(error)[:200], "pinned_attempts": n_att,
                   "pinned_pending": n_att < 3}
            db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                 + _jsonb(upd) + " where id = " + lit(str(row.get("id") or "")) + "::uuid")
            log("WARN", f"고정댓글 등록 실패 {video_id} ({n_att}/3): {str(error)[:140]}")
            continue
        upd = {"comment_id": comment_id, "pinned": pinned, "pinned_model": pinned_model,
               "pinned_pending": False, "pinned_status": "posted", "pinned_error": "",
               "pinned_at": now.isoformat(timespec="seconds"),
               "pinned_posted_at": now.isoformat(timespec="seconds")}
        db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
             + _jsonb(upd) + " where id = " + lit(str(row.get("id") or "")) + "::uuid")
        if ch == "nyunkkambbak" and nyun_affiliate_enabled() and bool(nyun_affiliate_conf().get("auto_pin")):
            # 2026-12-25 NY(A): 홍보팀 고정댓글 게시 직후 YouTube Studio 고정(Pin) 자동 1클릭(실패해도 댓글은 유지 → 수동 안내)
            try:
                from mw_youtube_pin import pin_comment_in_studio
                pin_result = pin_comment_in_studio(ch, video_id, comment_id=comment_id, text_head=pinned)
            except Exception as error:  # noqa: BLE001
                pin_result = {"ok": False, "reason": type(error).__name__ + ": " + str(error)[:120]}
            pin_upd = {"pin_status": "pinned" if pin_result.get("ok") else "manual_required",
                       "pin_result": pin_result, "pin_tried_at": now.isoformat(timespec="seconds")}
            db.q("update public.mp4_reviews set updated_at = now(), meta = coalesce(meta, '{}'::jsonb) || "
                 + _jsonb(pin_upd) + " where id = " + lit(str(row.get("id") or "")) + "::uuid")
            log("INFO" if pin_result.get("ok") else "WARN",
                f"고정댓글 자동 고정 {'완료' if pin_result.get('ok') else '실패(수동 필요)'} {video_id} — "
                f"{str(pin_result.get('reason') or pin_result.get('method') or '')[:120]}")
        try:  # sns_logs 에 고정댓글 등록 결과를 함께 남긴다
            db.q(
                "insert into public.sns_logs (source, slot_key, channel, platform, kind, topic, body, "
                "link_url, status, posted_url, evidence) values ("
                + ", ".join([
                    lit("p2_upload"), lit(str(row.get("slot_key") or "")), lit(ch), lit("youtube"),
                    lit("pinned_comment"), lit(f"{video_id} · {row.get('title') or ''}"[:300]), lit(pinned[:4000]),
                    lit(str(meta.get("link") or "")[:500]), lit("posted"),
                    lit(str(row.get("upload_url") or "")[:500]),
                    _jsonb({"mp4_review_id": str(row.get("id") or ""), "video_id": video_id,
                            "comment_id": comment_id, "model": pinned_model}),
                ]) + ") returning id::text as id"
            )
        except Exception as error:  # noqa: BLE001 - 로그 기록 실패가 등록을 되돌리지 않는다
            log("WARN", f"sns_logs 고정댓글 기록 실패 {video_id}: {str(error)[:120]}")
        try:  # 2026-12-22: 홍보(고정댓글) 완료 → dyn-promo-<rid8> 슬롯 schedule_runs done(🟢)
            link_url = str(row.get("upload_url") or "") or (
                f"https://www.youtube.com/watch?v={video_id}" if is_longform_row(row)
                else f"https://www.youtube.com/shorts/{video_id}")
            record_dyn_promo_done(db, str(row.get("id") or ""), video_id, comment_id, link_url, upd["pinned_at"])
        except Exception as error:  # noqa: BLE001 - 실행 기록 실패가 홍보 등록을 되돌리지 않는다
            log("WARN", f"dyn-promo 완료 기록 실패 {video_id} (dyn-promo-{str(row.get('id') or '')[:8]}): {str(error)[:140]}")
        log("INFO", f"고정댓글 등록 완료 {video_id} · comment {comment_id} · 카피 {pinned_model} (게시 시각 +1분)")
        done += 1
    return done

# ---------------------------------------------------------------- 업로드 (dry-run 기본)
def upload_review(db, row: dict) -> dict:
    """승인된 mp4_reviews 행을 채널에 업로드한다. 기본은 dry-run(실제 API 호출 없음)."""
    import mw_youtube
    review_id = str(row.get("id") or "")
    pre = mw_youtube.upload_precheck(db, review_id)
    if not pre.get("ok"):
        return {"ok": False, "reason": pre.get("reason") or "업로드 게이트 불통과"}
    monet = monetizable_link_guard(row)   # 2026-12-25 SHP — 채널별 수익화 몰(국내=쿠팡 · 직구=알리) 구매 링크만 업로드
    if monet:
        return {"ok": False, "skip": True, "reason": monet}
    guard = affiliate_link_guard(row, upload_validation=True)
    if guard:   # 2026-12-24 AL: 제휴 링크가 아닌 캐비넷 행은 업로드하지 않는다(안전 중단 — 호출부가 skipped 기록)
        return {"ok": False, "skip": True, "reason": guard}
    english = bool(_meta(row.get("channel")).get("english"))
    payload = build_upload_payload(row)
    errors = validate_payload(payload, english=english)
    if errors:
        return {"ok": False, "reason": "업로드 파라미터 오류: " + "; ".join(errors)}

    mode = (os.environ.get("LAB_UPLOAD_MODE") or "dry").strip().lower()
    if mode == "live":
        # 2026-12-19: 고정댓글은 6채널 공통 publish_at +1분(즉시 공개면 업로드 완료 +1분)에 홍보팀 카피라이터가 작성·등록
        # 2026-12-19: YouTube Data API v3 OAuth 실업로드 — 채널→계정 매핑·채널명 검증·videos.insert·썸네일·댓글
        from mw_youtube_oauth import (
            YouTubeOAuthError, account_for_channel, get_access_token, verify_channel,
            upload_video, set_thumbnail, insert_comment, missing_message,
        )
        channel = str(row.get("channel") or "")
        account = account_for_channel(channel)
        if not account:
            return {"ok": False, "reason": f"YouTube 계정 매핑 없음 — 채널 '{channel}'"}
        try:
            access = get_access_token(account, channel=channel)
        except YouTubeOAuthError as error:
            detail = str(error)
            if "없음" in detail:
                detail = missing_message(channel) + " · " + detail
            return {"ok": False, "reason": detail[:300]}
        ver = verify_channel(channel, access)
        if not ver.get("ok"):
            return {"ok": False, "reason": str(ver.get("reason") or "채널 확인 실패")[:300]}
        privacy = (os.environ.get("LAB_UPLOAD_PRIVACY") or "private").strip().lower()
        if privacy not in ("private", "unlisted", "public"):
            privacy = "private"
        payload["status"]["privacyStatus"] = privacy
        # 2026-12-19 확정 공개 시간표 — YouTube 예약 공개(publishAt). publishAt 을 쓰려면 privacyStatus 가
        # 반드시 'private' 여야 하고, 예약 시각은 미래(UTC ISO 8601)여야 한다. (public/unlisted 명시 테스트는 제외)
        scheduled_at = ""
        publish_at = ""
        if privacy == "private":
            nxt = publish_target_at(db, row)     # shop23 → 매일 23:00 빈 슬롯 순차(하루 1편) · 그 외 채널 정규 시간표
            if nxt:
                publish_at = to_publish_at_utc(nxt)
                payload["status"]["publishAt"] = publish_at
                scheduled_at = nxt.isoformat()
        # 2026-12-19 대표님 지시: 고정댓글은 6채널 공통 publish_at +1분(즉시 공개면 업로드 완료 +1분)에
        # 홍보팀 카피라이터가 작성해 등록한다 — 업로드 시점에는 달지 않는다.
        comment_pending = True
        pinned = ""
        pinned_model = ""
        _base_due = _utc_dt(publish_at) if publish_at else datetime.now(timezone.utc)
        pinned_due_at = (_base_due + timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        mp4_path = str(row.get("file_path") or "")
        if not mp4_path or not os.path.exists(mp4_path):
            return {"ok": False, "reason": "업로드할 MP4 파일이 서버에 없음: " + mp4_path}
        try:
            video_id = upload_video(access, mp4_path, payload)
        except YouTubeOAuthError as error:
            return {"ok": False, "reason": "YouTube 업로드 실패 — " + str(error)[:260]}
        note_parts = []
        thumb_path = os.path.splitext(mp4_path)[0] + ".jpg"
        if os.path.exists(thumb_path):
            try:
                set_thumbnail(access, video_id, thumb_path)
            except Exception as error:  # noqa: BLE001 - 썸네일 실패는 업로드 결과를 유지
                note_parts.append("썸네일 실패: " + str(error)[:100])
                log("WARN", f"YouTube 썸네일 등록 실패 {video_id}: {str(error)[:120]}")
        comment_id = ""
        note_parts.append(f"고정댓글 예약: {pinned_due_at} 이후 홍보팀 카피 작성·등록")
        log("INFO", f"고정댓글 보류 — {review_id[:8]} · {pinned_due_at} 에 홍보팀 카피 작성·등록 예정")
        url = (f"https://www.youtube.com/watch?v={video_id}" if is_longform_row(row)
               else f"https://www.youtube.com/shorts/{video_id}")   # 2026-12-25 NY(B): 롱폼은 /watch 주소
        log("INFO", f"업로드 live 완료 {review_id[:8]} · video={video_id} · privacy={privacy} · "
                    f"예약공개={scheduled_at or '-'} · 댓글={'등록' if comment_id else '실패'}")
        return {"ok": True, "mode": "uploaded", "video_id": video_id, "url": url, "payload": payload,
                "comment_id": comment_id, "account": account, "privacy": privacy,
                "publish_at": scheduled_at, "publish_at_utc": publish_at,
                "pinned": pinned, "pinned_model": pinned_model, "pinned_pending": comment_pending,
                "pinned_due_at": pinned_due_at,
                "note": " | ".join(note_parts)[:300]}
    video_id = "dry-run-" + review_id[:8]
    nxt = publish_target_at(db, row)
    scheduled_at = nxt.isoformat() if nxt else ""
    log("INFO", f"업로드 dry-run 검증 완료 {review_id[:8]} · 예약공개(예정)={scheduled_at or '-'} · "
                f"{payload['snippet']['title'][:50]}")
    return {"ok": True, "mode": "dry_run", "video_id": video_id, "url": "", "payload": payload,
            "publish_at": scheduled_at}


UPLOAD_DONE_NOTE = "업로드 완료"


def keep_upload_slot_done(db, review_id: str, row: dict, upload: dict, now=None, promo_slot: str = "") -> str:
    """2026-12-25 MP: 업로드 완료 → mp4-wait-<rid8> 을 그날 하루 '제작 완료(🟢)' 슬롯으로 유지한다.

    · 전에는 업로드 완료 때 mp4-wait-<rid8> 를 enabled=false 로 꺼서 #week 에 홍보 슬롯 1개만 남았다
      (영상제작·홍보 2종 짝 → 1종). 이제 같은 행을 category='제작' · detail.role='mp4_done' 으로 바꿔
      업로드한 날 날짜 · 업로드 시각으로 옮기고 schedule_runs done(attempt=1) 을 남긴다 → 화면 상태 🟢 완료.
    · 짝 번호(#N)는 detail.mp4_review_id 가 같아 week.js buildPairNoMap 이 홍보 슬롯과 같은 번호로 묶는다.
    · 같은 리뷰의 대기 행이 없으면(원천 1회성 슬롯이 자리였던 경우) 새로 만든다 — slot_key 기준 멱등 upsert.
    · 시각 기준은 mp4_reviews.uploaded_at(KST) — 재호출·지연 처리에도 같은 once_date·start_min(멱등).
      (uploaded_at 을 못 읽으면 호출 시각 now 로 계속.)
    · 순서(2026-12-25 UP-1 정정): 슬롯 upsert 먼저 → 실행기록 done. schedule_runs.slot_key 는
      schedule_plan(slot_key) 를 참조하는 FK 라(2026-12-18_1900_schedule_routines.sql 56행) 부모 슬롯이 없으면
      실행기록 insert 가 HTTP 400 으로 실패한다 — 실측 2026-12-25 17:42:04 UGREEN 직구 1편(170c9910 ·
      1회성 emg- 슬롯 출고라 mp4-wait 행 없음): '동적 공개·홍보 슬롯 배정 실패: HTTP Error 400'.
      실행기록 insert 가 실패하면 방금 켠 슬롯을 enabled=false 로 되돌려 '완료 기록 없는 켜진 제작 슬롯'을 막는다.
    · detail 에 runner·handler 가 없다(register_pending_slot 과 같은 키) → mw_routines.PLAN_SQL
      (detail->>'runner'='server') 밖이라 tick·_deadline_sweep 대상이 아니다(다음 주 같은 요일에도).
      upsert 병합 때 runner·handler·emergency·reschedule 키는 지워(있다면) 그 보장을 실행 시점에도 닫는다.
    · once_date=오늘 · weekdays=오늘 뿐이라 다음 날 #week(get_schedule_week 의 once_date 조인)에도 안 나온다.
    """
    rid = str(review_id or "")
    rid8 = rid[:8]
    if not rid8:
        return ""
    now = now or datetime.now(KST)
    try:  # 2026-12-25 MP v1.2: 업로드 시각(uploaded_at KST)으로 고정 — 재호출에도 같은 날짜·시각
        _got = db.q("select to_char(uploaded_at at time zone 'Asia/Seoul', 'YYYY-MM-DD\"T\"HH24:MI:SS') as up_k "
                    "from public.mp4_reviews where id = " + lit(rid) + "::uuid")
        _upk = str((_got[0] or {}).get("up_k") or "") if isinstance(_got, list) and _got and isinstance(_got[0], dict) else ""
        if _upk:
            now = datetime.fromisoformat(_upk).replace(tzinfo=KST)
    except Exception:  # noqa: BLE001 — uploaded_at 조회 실패 시 호출 시각(now)으로 계속
        pass
    key = "mp4-wait-" + rid8
    day = now.date().isoformat()
    mins = now.hour * 60 + now.minute
    ch_key = str(row.get("channel") or "")
    title = short_name(ch_key or "vector")
    video_id = str(upload.get("video_id") or "")
    url = str(upload.get("url") or "")
    link_url = url or (f"https://www.youtube.com/shorts/{video_id}" if video_id else "")
    ev = {"mp4_review_id": rid, "upload_video_id": video_id, "youtube_id": video_id, "upload_url": link_url,
          "publish_at": str(upload.get("publish_at") or ""), "dyn_promo_slot": str(promo_slot or "")}
    done_detail = {"role": "mp4_done", "mp4_review_id": rid, "channel": ch_key,
                   "upload_video_id": video_id, "youtube_id": video_id, "upload_url": url,
                   "publish_at": str(upload.get("publish_at") or ""), "dyn_promo_slot": str(promo_slot or ""),
                   "uploaded_at": now.isoformat(timespec="seconds"), "note": "업로드 완료 — 제작 완료"}
    db.q(  # ① 완료 슬롯 upsert (schedule_plan) — schedule_runs.slot_key FK 부모라 실행기록보다 먼저(UP-1)
        "insert into public.schedule_plan (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, "
        "category, assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates) values ("
        + lit(key) + ", 'slot', 'work', '{" + str(now.isoweekday()) + "}', " + str(mins) + ", " + str(mins) + ", "
        + lit(title[:150]) + ", " + _jsonb(done_detail) + ", '제작', '—', '', 0, false, 53, true, "
        + lit(day) + "::date, '{}') "
        "on conflict (slot_key) do update set weekdays = excluded.weekdays, start_min = excluded.start_min, "
        "end_min = excluded.end_min, title = excluded.title, category = '제작', "
        "detail = (coalesce(public.schedule_plan.detail, '{}'::jsonb) - 'runner' - 'handler' - 'emergency' - 'reschedule') || "
        + _jsonb(done_detail) + ", "
        "enabled = true, once_date = " + lit(day) + "::date, updated_at = now()"
    )
    try:
        db.q(  # ② 실행기록 done (schedule_runs)
            "insert into public.schedule_runs "
            "(slot_key, run_date, attempt, status, started_at, finished_at, note, link_url, "
            "evidence, source, tries, next_retry_at, updated_at) values ("
            + lit(key) + ", " + lit(day) + "::date, 1, 'done', now(), now(), "
            + lit(UPLOAD_DONE_NOTE) + ", " + lit(link_url[:500]) + ", "
            + _jsonb(ev) + ", 'cron', 1, null, now()) "
            "on conflict (slot_key, run_date, attempt) do update set "
            "status = 'done', finished_at = now(), note = excluded.note, link_url = excluded.link_url, "
            "evidence = coalesce(public.schedule_runs.evidence, '{}'::jsonb) || excluded.evidence, "
            "updated_at = now(), next_retry_at = null"
        )
    except Exception:  # ② 실패 → 방금 켠 슬롯을 되돌려 '완료 기록 없는 켜진 제작 슬롯'을 남기지 않는다
        db.q("update public.schedule_plan set enabled = false, updated_at = now() where slot_key = " + lit(key))
        raise
    return key


# ---------------------------------------------------------------- 홍보팀 후속 + W1 체크인
def promo_followup(db, row: dict, upload: dict) -> dict:
    """업로드 완료 → 홍보팀(모아) 후속 task + 오늘의 promo 슬롯 schedule_runs done 체크인."""
    meta = _meta(row.get("channel"))
    review_id = str(row.get("id") or "")
    title = str(row.get("title") or "")
    video_id = str(upload.get("video_id") or "")
    link = str(((row.get("meta") or {}) or {}).get("link") or "")
    pin = build_pinned_comment(row)          # 참고용 기본 템플릿 (실제 게시 문구는 게시 시각 +1분에 카피라이터가 작성)
    pinned_model = str(upload.get("pinned_model") or "template")
    if is_shop23(row):
        # 12-17 기획 — 등대·벡터 맞춤 상품 쇼츠는 트래픽 탭·SNS 게재 제외(유튜브 쇼츠 단독)
        rules = (
            "■ 채널: 등대·벡터 상품 쇼츠(23:00 공개) 규칙\n"
            "- SNS 게재 제외(인스타·스레드·커뮤니티 게시 없음 · 트래픽 탭 별도 분리 없음)\n"
            "- 유튜브 고정댓글(대가성 문구 포함) + 프로필 링크(허브)만\n"
            "- 대가성 고지 3중: 설명란 첫 줄·고정댓글(자동) · 화면 '광고' 배지(영상)\n"
        )
    elif meta["shopping"]:
        rules = (
            "■ 채널: 쇼핑 2곳 규칙\n"
            "- 자체 허브 등록은 업로드 시 자동 (mw_hub_register · commerce_products)\n"
            "- @comma.seat 인스타 릴스·스레드 게시 (상품 실물 노출 필수)\n"
            "- 유튜브 고정댓글: 제휴 링크 + 출처\n"
        )
    else:
        rules = (
            "■ 채널: 정보성 4곳 규칙\n"
            "- 유튜브 고정댓글 게시: 출처·링크\n"
            "- 유튜브 커뮤니티 게시(커뮤니티 글쓰기 탭 사용 가능한 계정만)\n"
        )
    desc = "\n".join([
        "■ P2 승인 → 업로드 완료 자동 후속 (홍보팀)",
        f"- 채널: {meta['name']} ({row.get('channel') or ''})",
        f"- 제목: {title}",
        f"- 업로드 영상 ID: {video_id}" + (" (dry-run 검증)" if upload.get("mode") == "dry_run" else ""),
        f"- 업로드 링크: {upload.get('url') or '(dry-run — 실제 링크 없음)'}",
        f"- 공개 예약(publishAt): {upload.get('publish_at') or '(즉시 공개 또는 미정)'}",
        (f"- 고정댓글: 등록됨(comment id {upload.get('comment_id')}) — 유튜브 API는 '고정'이 안 돼 Studio에서 직접 상단 고정해 주세요"
         if upload.get("comment_id") else
         (f"- 고정댓글: {upload.get('pinned_due_at') or '게시 시각 +1분'} 이후 홍보팀 카피라이터가 작성·등록 대기(pinned_pending)"
          if upload.get("pinned_pending") else "")),
        f"- mp4_review_id: {review_id}",
        f"- W1 슬롯: {row.get('slot_key') or '-'} · {row.get('run_date') or '-'}",
        (f"- SNS 배정 시각: 업로드 완료 {datetime.now(KST):%m-%d %H:%M} KST (유튜브 ID 확보 시점 동적 배정)"
         f" · 고정댓글 예정 {upload.get('pinned_due_at') or '게시 시각 +1분'}"),
        "",
        rules.strip(),
        "",
        "■ 고정댓글 초안 (참고 템플릿 — 게시 시각 +1분에 홍보팀 카피라이터가 작성·등록)",
        pin,
        ("\n■ 참고 링크: " + link) if link else "",
    ])[:4000]
    task_title = f"[홍보 후속] {meta['name']} · {title}"[:190]
    created_by = "(select representative_user_id from app_private.settings where singleton)"
    data = db.q(
        "insert into public.tasks (title, description, status, assignee, created_by) values ("
        + lit(task_title) + ", " + lit(desc) + ", 'pending', '모아', " + created_by + ") returning id::text as id"
    )
    task_id = str(data[0]["id"]) if isinstance(data, list) and data else ""

    # 2026-12-22 SC-AB: 업로드 완료 +30분 예약공개 · +31분 홍보(고정댓글+SNS) 동적 슬롯 행 + 제작 슬롯 evidence 연결
    now = datetime.now(KST)
    run_date = now.date().isoformat()
    ch_key = str(row.get("channel") or "")
    try:
        _pa = datetime.fromisoformat(str(upload.get("publish_at") or "").replace("Z", "+00:00")) if upload.get("publish_at") else None
    except Exception:  # noqa: BLE001
        _pa = None
    pub_dt = _pa.astimezone(KST) if _pa else None
    promo_dt = (pub_dt + timedelta(minutes=1)) if pub_dt else None
    slot_key = ""
    rid8 = review_id[:8]
    ch_short = short_name(ch_key or meta.get("key") or "vector")   # 2026-12-22 대표님 지시: 짧은 채널명(등대/벡터/…)
    try:
        if pub_dt:
            def _dyn_row(key, dt, cat, row_title, extra):
                mins = dt.hour * 60 + dt.minute
                d = {"dynamic": True, "mp4_review_id": review_id, "promo_task_id": task_id,
                     "upload_video_id": video_id, "youtube_id": video_id, "upload_url": upload.get("url") or "",
                     "publish_at": upload.get("publish_at") or "",
                     "promo_at": promo_dt.isoformat() if promo_dt else "", "channel": ch_key,
                     "source_slot_key": str(row.get("slot_key") or ""), "source_run_date": str(row.get("run_date") or "")}
                d.update(extra)
                db.q(
                    "insert into public.schedule_plan (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, "
                    "category, assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates) values ("
                    + lit(key) + ", 'slot', 'work', '{" + str(dt.isoweekday()) + "}', " + str(mins) + ", " + str(mins) + ", "
                    + lit(row_title[:150]) + ", " + _jsonb(d) + ", " + lit(cat) + ", '—', '', 0, false, 52, true, "
                    + lit(dt.date().isoformat()) + "::date, '{}') "
                    "on conflict (slot_key) do update set start_min = excluded.start_min, end_min = excluded.end_min, "
                    "weekdays = excluded.weekdays, once_date = excluded.once_date, title = excluded.title, "
                    "detail = excluded.detail, category = excluded.category, enabled = true, updated_at = now()"
                )

            if promo_dt:
                _dyn_row("dyn-promo-" + rid8, promo_dt, "홍보", ch_short + "(홍보)", {"role": "promo"})
            slot_key = ("dyn-promo-" + rid8) if promo_dt else ""
            src_slot = str(row.get("slot_key") or "")
            src_date = str(row.get("run_date") or run_date)
            if src_slot and src_date and src_date != "None":
                db.q(
                    "update public.schedule_runs set evidence = coalesce(evidence, '{}'::jsonb) || "
                    + _jsonb({"mp4_review_id": review_id, "upload_video_id": video_id, "youtube_id": video_id,
                              "upload_url": upload.get("url") or "", "publish_at": upload.get("publish_at") or "",
                              "dyn_promo_slot": slot_key})
                    + ", updated_at = now() where slot_key = " + lit(src_slot) + " and run_date = " + lit(src_date)
                    + "::date and attempt = 1"
                )
        # 2026-12-25 MP: 업로드 완료 → 대기 슬롯(mp4-wait-<rid8>)을 그날 하루 '제작 완료(🟢)'로 유지 — 홍보와 2종 짝
        #   mode 전수: upload_review 가 ok=True 로 돌려주는 mode 는 'uploaded'(LIVE) · 'dry_run'(검증) 둘뿐이고
        #   실패·스킵(ok=False)은 _run_approved 가 promo_followup 을 부르지 않는다 → 여기서 != uploaded 는 곧 dry_run.
        if str(upload.get("mode") or "") == "uploaded":
            keep_upload_slot_done(db, review_id, row, upload, now, promo_slot=("dyn-promo-" + rid8) if promo_dt else "")
        else:  # dry_run 검증 업로드 — 실제 업로드가 아니므로 전처럼 끈다
            db.q("update public.schedule_plan set enabled = false, updated_at = now() "
                 "where slot_key = " + lit("mp4-wait-" + rid8) + " and enabled")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"동적 공개·홍보 슬롯 배정 실패: {str(error)[:140]}")
    log("INFO", f"홍보 후속 task #{task_id[:8] if task_id else '?'} — 동적 슬롯 {slot_key or '-'} ({run_date})")
    return {"task_id": task_id, "slot_key": slot_key, "run_date": run_date}
