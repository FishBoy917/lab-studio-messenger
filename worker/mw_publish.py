# -*- coding: utf-8 -*-
"""mw_publish.py — 확정 공개 시간표(2026-12-19) 단일 기준.

대표님 확정(2026-12-19 08:02 KST · 현업 회의안 · 모아 #d1d9f098 · 마크 #6319f2aa 합의 · 08:2x 정정 #58062)
  - 쇼핑 2채널: 쉼표의자리(comma) 매일 10:00 / 쉼표 직구템(commafinds) 매일 16:00
  - 비쇼핑 4채널(10:00 / 12:00 / 16:00 체계 · 모아 #5bb182a6 · 마크 #7185606c 합의):
      눈깜빡(nyunkkambbak)      매일 12:00
      등대지기(lighthouse)      화·금 12:00   (제작 03:00 화·금 유지)
      벡터 라이더 랩(vector)    월·목 10:00   (제작 03:00 월·목 유지 — 라이더는 10~20시에 오토바이 위에서 본다, 18:30은 저녁 피크라 부적합)
      가끔,상추(gakkeum)        정규 편성 없음 — 소재 생길 때 수시/긴급 편성(다음 비쇼핑 공개 시각 10:00·12:00·16:00 중 가장 빠른 것)
  - 기존 21:00·23:00 상품 공개 타임 폐지 · 18:30 슬롯 없음(벡터 10:00 이동으로 폐지).
  - 홍보팀 10:00/16:00 루틴 연동: promo-1000 ↔ comma(10:00 공개) · promo-1600 ↔ commafinds(16:00 공개).

쓰는 곳
  · worker/mw_upload.py — upload_review(YouTube 예약 공개 publishAt) · promo_followup(홍보 슬롯 짝)
  · worker/mw_sns.py — run_promo(홍보 루틴 슬롯 → 채널)
  · sql/2026-12-19_0815_publish_timetable.sql · 2026-12-19_0835_publish_vector_1000.sql — schedule_plan kind='publish' 행(PUBLISH_SLOTS 와 같은 내용)
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from mw_core import KST

# 채널 → 공개 시각표 (KST · 요일 1=월 … 7=일)
PUBLISH_SCHEDULE = {
    "comma":        {"times": ("10:00",), "weekdays": (1, 2, 3, 4, 5, 6, 7), "promo_slot": "promo-1000"},
    "commafinds":   {"times": ("16:00",), "weekdays": (1, 2, 3, 4, 5, 6, 7), "promo_slot": "promo-1600"},
    "nyunkkambbak": {"times": ("12:00",), "weekdays": (1, 2, 3, 4, 5, 6, 7)},
    "lighthouse":   {"times": ("12:00",), "weekdays": (2, 5)},
    "vector":       {"times": ("10:00",), "weekdays": (1, 4)},
    # 가끔,상추 — 정규 편성 없음(수시/긴급 편성분만 다음 비쇼핑 공개 시각에 공개)
    "gakkeum":      {"times": ("10:00", "12:00", "16:00"), "weekdays": (1, 2, 3, 4, 5, 6, 7)},
}

# 2026-12-19 확정 전 21·23시 포함 구 공개 슬롯 (schedule_plan 에서 삭제)
OLD_PUBLISH_SLOTS = ("publish-0830", "publish-0930", "publish-1200", "publish-1500", "publish-2130", "publish-2330")

# W1 시간표 schedule_plan(kind='publish' · 표시 전용, runner 없음) — SQL 마이그레이션과 같은 내용
PUBLISH_SLOTS = (
    {"slot_key": "publish-1000", "weekdays": (1, 2, 3, 4, 5, 6, 7), "time": "10:00", "channel": "comma",
     "title": "쉼표의자리 공개"},
    {"slot_key": "publish-1000-vector", "weekdays": (1, 4), "time": "10:00", "channel": "vector",
     "title": "벡터 라이더 랩 공개"},
    {"slot_key": "publish-1200", "weekdays": (1, 2, 3, 4, 5, 6, 7), "time": "12:00", "channel": "nyunkkambbak",
     "title": "눈깜빡 공개"},
    {"slot_key": "publish-1200-lighthouse", "weekdays": (2, 5), "time": "12:00", "channel": "lighthouse",
     "title": "등대지기 공개"},
    {"slot_key": "publish-1600", "weekdays": (1, 2, 3, 4, 5, 6, 7), "time": "16:00", "channel": "commafinds",
     "title": "쉼표 직구템 공개"},
)

# 홍보팀 10:00 / 16:00 루틴 ↔ 공개 채널 짝
PROMO_SLOT_CHANNEL = {"promo-1000": "comma", "promo-1600": "commafinds"}

PUBLISH_LEAD_MIN = 10   # 예약 공개(publishAt)는 지금부터 최소 이만큼 뒤(YouTube 예약 최소 여유)


def _minutes(hhmm: str) -> int:
    hh, mm = str(hhmm or "").split(":")
    return int(hh) * 60 + int(mm)


def next_publish_at(channel: str, now: datetime | None = None, lead_min: int = PUBLISH_LEAD_MIN) -> datetime | None:
    """채널의 다음 공개 시각(KST tz-aware) — now+lead_min 이후 가장 빠른 시간표 시각. 모르는 채널은 None."""
    spec = PUBLISH_SCHEDULE.get(str(channel or "").strip())
    if not spec:
        return None
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    earliest = now.astimezone(KST) + timedelta(minutes=max(0, int(lead_min or 0)))
    weekdays = tuple(int(x) for x in (spec.get("weekdays") or ()))
    times = sorted(spec.get("times") or ())
    if not times:
        return None
    for add in range(0, 15):          # 2주 안에 언젠가는 잡힌다
        day = (earliest + timedelta(days=add)).date()
        if weekdays and day.isoweekday() not in weekdays:
            continue
        for hhmm in times:
            minute = _minutes(hhmm)
            cand = datetime(day.year, day.month, day.day, minute // 60, minute % 60, tzinfo=KST)
            if cand >= earliest:
                return cand
    return None


def to_publish_at_utc(dt: datetime) -> str:
    """KST 시각 → YouTube `status.publishAt` 값 — ISO 8601 UTC(`YYYY-MM-DDTHH:MM:SSZ`)."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def publish_at_utc(channel: str, now: datetime | None = None, lead_min: int = PUBLISH_LEAD_MIN) -> str:
    """YouTube videos.insert `status.publishAt` 값 — ISO 8601 UTC(`YYYY-MM-DDTHH:MM:SSZ`). 없으면 ''."""
    dt = next_publish_at(channel, now=now, lead_min=lead_min)
    if not dt:
        return ""
    return to_publish_at_utc(dt)


def promo_slot_for_channel(channel: str) -> str:
    """채널 공개와 짝인 홍보 루틴 슬롯(쇼핑 2채널만). 비쇼핑은 ''."""
    return str((PUBLISH_SCHEDULE.get(str(channel or "").strip()) or {}).get("promo_slot") or "")


def promo_channel_for_slot(slot_key: str, default: str = "comma") -> str:
    """홍보 루틴 슬롯(10:00/16:00)이 담당하는 채널 — promo-1000 → comma, promo-1600 → commafinds."""
    return PROMO_SLOT_CHANNEL.get(str(slot_key or "").strip(), default)
