# -*- coding: utf-8 -*-
"""mw_publish.py — 확정 공개 시간표(2026-12-19) 단일 기준.

대표님 확정(2026-12-19 08:02 KST · 현업 회의안 · 모아 #d1d9f098 · 마크 #6319f2aa 합의 · 08:2x 정정 #58062)
  - 쇼핑 2채널: 쉼표의자리(comma) 매일 10:00 / 쉼표 직구템(commafinds) 매일 16:00
  - 비쇼핑 4채널(10:00 / 12:00 / 16:00 체계 · 모아 #5bb182a6 · 마크 #7185606c 합의):
      눈깜빡(nyunkkambbak)      매일 12:00
      등대지기(lighthouse)      화·금 12:00   (제작 03:00 화·금 유지)
      벡터 라이더 랩(vector)    월·목 10:00   (제작 03:00 월·목 유지 — 라이더는 10~20시에 오토바이 위에서 본다, 18:30은 저녁 피크라 부적합)
      오늘의 한 장(gakkeum)     정규 편성 없음 — 소재 생길 때 수시/긴급 편성(다음 비쇼핑 공개 시각 10:00·12:00·16:00 중 가장 빠른 것)
  - 2027-01-02 STAB-3(v1.4 공개 시간표 09/13/18 동기화 — 뉴스 3채널):
      오늘의 한 장(gakkeum) 09:00 · 벡터 라이더 랩(vector) 13:00 · 등대지기(lighthouse) 18:00 — 매일 · 이슈 있을 때만(news 슬롯 시각)
      · 업로드 예약 공개(publish_target_at)는 종전대로 업로드 + 30분 유지(뉴스 슬롯이 제작 시작 시각이라 next_publish_at 엄격 적용 시 익일로 밀림)
  - 기존 21:00·23:00 상품 공개 타임 폐지 · 18:30 슬롯 없음(벡터 10:00 이동으로 폐지).
  - 홍보팀 10:00/16:00 루틴 연동: promo-1000 ↔ comma(10:00 공개) · promo-1600 ↔ commafinds(16:00 공개).

쓰는 곳
  · worker/mw_upload.py — upload_review(YouTube 예약 공개 publishAt) · promo_followup(홍보 슬롯 짝)
  · worker/mw_sns.py — run_promo(홍보 루틴 슬롯 → 채널)
  · sql/2026-12-19_0815_publish_timetable.sql · 2026-12-19_0835_publish_vector_1000.sql — schedule_plan kind='publish' 행(PUBLISH_SLOTS 와 같은 내용)

등대지기·벡터 '쇼핑 쇼츠' 전용 트랙 — 2026-12-19 대표님 지시 #58085·#58097 (모아 #120e49a1 · 마크 #10873bd9 합의)
  · 대표님 승인(mp4_reviews pending → approved) 뒤 업로드할 때만 이 트랙을 쓴다.
  · 공개 시각은 정규 시간표(등대 12:00 · 벡터 10:00)가 아니라 **매일 23:00 KST**, 하루 1편.
  · 이미 예약된 23:00(publish_at)은 건너뛰고 가장 이른 빈 23:00 으로 순차 배정한다(next_shop23_publish_at).
  · 판별: mp4_reviews.meta.publish_track == 'shop23' (또는 slot_key 'shop23-…').
  · sql/2026-12-19_0900_shop23_lighthouse_vector.sql — shop23-produce-1030 · publish-2300-shop 행
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from mw_core import KST
from mw_channel_config import PUBLISH_SCHEDULE, PUBLISH_SLOTS, SHOP23_CHANNELS

# 2026-12-19 확정 전 21·23시 포함 구 공개 슬롯 (schedule_plan 에서 삭제)
OLD_PUBLISH_SLOTS = ("publish-0830", "publish-0930", "publish-1200", "publish-1500", "publish-2130", "publish-2330")

PUBLISH_LEAD_MIN = 30   # 예약 공개(publishAt)는 지금부터 최소 30분 뒤 — 안정화 여유 (2026-12-19 대표님 지시)
EXTRA_LEAD_MIN = 30      # 추가·긴급 편성(emg-*)·수시 채널 안정화 여유 — 승인/업로드 시점 +30분 예약 공개
# 2027-01-02 STAB-3 — 공개 시간표 09/13/18 동기화: 오늘의 한 장도 09:00 정규 공개 시각(news-0900 슬롯)을 가진다
NO_REGULAR_SCHEDULE = ()   # (구) 오늘의 한 장 정규 편성 없음 → 해소
# 2026-12-26 대표님(11:03 KST): "쇼핑도 채널도 업로드 간격을 넓게 잡아야 할 것 같은데"
#   쇼핑 2채널 공개 시각표 — 같은 채널 당일 2편은 최소 6시간(실제 8.5~9시간) 간격.
SHOP_PUBLISH_SLOTS = {"comma": ("09:30", "18:30"), "commafinds": ("11:30", "20:00")}
SHOP_PUBLISH_MIN_GAP_MIN = 360      # 같은 채널 같은 날 공개 간격 최소 6시간
# 2026-12-29 SD(대표님 03:27 "어제 건이 오늘 왜 올라오는지"): 하루 생성 2편 = 공개 칸 2개 구조에서 마지막 정규 칸의
#   30분 리드를 놓치거나 정규 칸이 다 차면 다음 날로 밀려 도미노가 됐다 → 당일 늦은(보조) 칸으로 소화한다.
#   · 늦은 칸 = 마지막 정규 칸 +30분 격자 ~ 야간 상한(SHOP_PUBLISH_NIGHT_CAP 22:30) 이내
#   · 같은 날 이미 잡힌 공개 시각과는 최소 SHOP_PUBLISH_LATE_MIN_GAP_MIN(120분) 간격(정규 칸 6시간 규칙은 그대로)
SHOP_PUBLISH_NIGHT_CAP = "22:30"      # 당일 소화 상한 — 이 시각을 넘기면 다음 날 정규 칸으로
SHOP_PUBLISH_LATE_STEP_MIN = 30       # 늦은 칸 격자(분) — 마지막 정규 칸 +30분부터
SHOP_PUBLISH_LATE_MIN_GAP_MIN = 120   # 늦은 칸은 같은 날 기존 공개 시각과 최소 2시간 간격
# 2026-12-29 SD v1.1(뮤즈 TASK-386 필수 보완) — 늦은 칸도 채널당 하루 공개 상한(일일 목표 2편)을 넘기지 않는다.
#   정규 2칸이 이미 다 찬 날(예약 2편)에는 늦은 칸을 쓰지 않고 다음 날 정규 칸으로 넘긴다 — 당일 3편째 공개 금지.
SHOP_PUBLISH_DAILY_CAP = 2            # 채널당 하루 공개 상한(일일 목표 2편과 같은 수)


class ShopPublishCapError(RuntimeError):
    """R-11/R-5 하드 단언 — 채널당 하루 공개 상한(SHOP_PUBLISH_DAILY_CAP)을 넘는 예약 공개 시도."""


def shop_publish_cap_guard(channel: str, when: datetime, reserved=()) -> None:
    """R-11/R-5 — 대체 루프·캐치업이 같이 성공해도 채널당 하루 2편을 넘겨 예약하지 않는다(하드 단언).

    when(KST 공개 시각)의 날짜에 이미 예약된(reserved) 공개가 SHOP_PUBLISH_DAILY_CAP 이상이면 예외.
    next_shop_publish_at 이 후보 시각을 돌려주기 직전에 반드시 통과한다.
    """
    channel = str(channel or "").strip()
    if channel not in SHOP_PUBLISH_SLOTS:
        return
    if when.tzinfo is None:
        when = when.replace(tzinfo=KST)
    when = when.astimezone(KST)
    day = when.date()
    taken = []
    for item in (reserved or ()):
        text = str(item or "").strip()
        if not text:
            continue
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        taken.append(dt.astimezone(KST))
    same_day = [t for t in taken if t.date() == day and to_publish_at_utc(t) != to_publish_at_utc(when)]
    if len(same_day) >= SHOP_PUBLISH_DAILY_CAP:
        raise ShopPublishCapError(
            f"쇼핑 공개 상한 초과 차단 — {channel} {day.isoformat()} 이미 {len(same_day)}편 예약(상한 {SHOP_PUBLISH_DAILY_CAP})")


def _minutes(hhmm: str) -> int:
    hh, mm = str(hhmm or "").split(":")
    return int(hh) * 60 + int(mm)


def next_publish_at(channel: str, now: datetime | None = None, lead_min: int = PUBLISH_LEAD_MIN) -> datetime | None:
    """채널의 다음 공개 시각(KST tz-aware) — now+lead_min 이후 가장 빠른 시간표 시각. 모르는 채널은 None."""
    if str(channel or "").strip() in NO_REGULAR_SCHEDULE:
        return None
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


def next_extra_publish_at(now: datetime | None = None, lead_min: int = EXTRA_LEAD_MIN) -> datetime:
    """추가·긴급 편성(emg-*)·수시 채널 예약 공개 시각(KST) — 지금부터 lead_min(30)분 뒤."""
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    return now.astimezone(KST) + timedelta(minutes=max(0, int(lead_min or 0)))


def _shop_late_slots(slots) -> list:
    """2026-12-29 SD — 당일 늦은(보조) 칸 후보: 마지막 정규 칸 +30분 격자 ~ 야간 상한(SHOP_PUBLISH_NIGHT_CAP) 이내."""
    out: list = []
    minute = _minutes(slots[-1]) + SHOP_PUBLISH_LATE_STEP_MIN
    cap = _minutes(SHOP_PUBLISH_NIGHT_CAP)
    while minute <= cap:
        out.append("%02d:%02d" % (minute // 60, minute % 60))
        minute += SHOP_PUBLISH_LATE_STEP_MIN
    return out


def next_shop_publish_at(channel: str, now: datetime | None = None, reserved=(),
                         lead_min: int = PUBLISH_LEAD_MIN) -> datetime | None:
    """쇼핑 2채널 다음 공개 시각(KST) — 채널 공개 시각표(쉼표의자리 09:30·18:30 / 쉼표 직구템 11:30·20:00)에서
    지금+lead_min 이후의 가장 빠른 빈 칸. 이미 예약된(reserved) 시각과 같은 날 6시간 미만 간격이면 건너뛴다.
    2026-12-29 SD: 마지막 정규 칸의 30분 리드를 놓쳐 그 칸이 비어 있으면(그날 공개 예약 < SHOP_PUBLISH_DAILY_CAP 2편)
    다음 날로 넘기지 않고 당일 늦은(보조) 칸(마지막 정규 칸 +30분 격자 ~ 22:30 · 같은 날 기존 공개와 최소 2시간 간격)으로 소화한다.
    SD v1.1: 그날 공개 예약이 이미 2편(정규 2칸)이면 늦은 칸을 쓰지 않는다(당일 3편째 금지 — 다음 날 정규 칸)."""
    slots = SHOP_PUBLISH_SLOTS.get(str(channel or "").strip())
    if not slots:
        return None
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    earliest = now.astimezone(KST) + timedelta(minutes=max(0, int(lead_min or 0)))
    taken: list = []
    for item in (reserved or ()):
        text = str(item or "").strip()
        if not text:
            continue
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=KST)
            taken.append(dt.astimezone(KST))
        except ValueError:
            continue
    taken_utc = {to_publish_at_utc(dt) for dt in taken}
    late_slots = _shop_late_slots(slots)
    for add in range(0, 14):
        day = earliest.date() + timedelta(days=add)
        for hhmm in slots:
            minute = _minutes(hhmm)
            cand = datetime(day.year, day.month, day.day, minute // 60, minute % 60, tzinfo=KST)
            if cand < earliest:
                continue
            if to_publish_at_utc(cand) in taken_utc:
                continue
            if any(t.date() == cand.date()
                   and abs((cand - t).total_seconds()) < SHOP_PUBLISH_MIN_GAP_MIN * 60 for t in taken):
                continue
            try:   # R-11 하드 단언 — 그날 이미 상한(2편)이면 이 후보는 버린다(중복 공개 예약 0)
                shop_publish_cap_guard(channel, cand, reserved)
            except ShopPublishCapError:
                continue
            return cand
        # 2026-12-29 SD — 오늘 정규 칸이 다 찼거나 마지막 칸 리드가 지났으면 다음 날로 넘기지 않고 당일 늦은 칸으로 소화
        #   SD v1.1(뮤즈 TASK-386 필수 보완) — 단, 그날 공개 예약이 이미 일일 상한(2편)이면 늦은 칸을 쓰지 않는다
        #   (정규 2칸이 찬 날 늦은 칸으로 3편째를 당일 공개하지 않는다 — 다음 날 정규 칸으로).
        if add == 0 and sum(1 for t in taken if t.date() == day) < SHOP_PUBLISH_DAILY_CAP:
            for hhmm in late_slots:
                minute = _minutes(hhmm)
                cand = datetime(day.year, day.month, day.day, minute // 60, minute % 60, tzinfo=KST)
                if cand < earliest:
                    continue
                if to_publish_at_utc(cand) in taken_utc:
                    continue
                if any(t.date() == cand.date()
                       and abs((cand - t).total_seconds()) < SHOP_PUBLISH_LATE_MIN_GAP_MIN * 60 for t in taken):
                    continue
                try:   # R-11 하드 단언 — 늦은(보조) 칸도 당일 2편 상한을 넘지 않는다
                    shop_publish_cap_guard(channel, cand, reserved)
                except ShopPublishCapError:
                    continue
                return cand
    return None


def is_extra_schedule(value) -> bool:
    """mp4_reviews 행(dict)이 추가·긴급 편성인가 — slot_key 가 emg- 로 시작하거나 meta.emergency 가 True."""
    if not isinstance(value, dict):
        return False
    if str(value.get("slot_key") or "").strip().startswith("emg-"):
        return True
    meta = value.get("meta")
    if isinstance(meta, dict):
        if meta.get("emergency") is True or str(meta.get("emergency") or "").strip().lower() == "true":
            return True
        if str(meta.get("slot_key") or "").strip().startswith("emg-"):
            return True
    return False


def to_publish_at_utc(dt: datetime) -> str:
    """KST 시각 → YouTube `status.publishAt` 값 — ISO 8601 UTC(`YYYY-MM-DDTHH:MM:SSZ`)."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def publish_at_utc(channel: str, now: datetime | None = None, lead_min: int = PUBLISH_LEAD_MIN) -> str:
    """YouTube videos.insert `status.publishAt` 값 — ISO 8601 UTC(`YYYY-MM-DDTHH:MM:SSZ`). 없으면 ''."""
    dt = next_publish_at(channel, now=now, lead_min=lead_min)
    if not dt:
        return ""
    return to_publish_at_utc(dt)


# 2026-12-21: 홍보 고정 슬롯(promo-1000·1600) 제거 — promo_slot_for_channel / promo_channel_for_slot 삭제.


# ---------------------------------------------------------------- 등대지기·벡터 쇼핑 쇼츠 23:00 트랙 (2026-12-19)
SHOP23_TRACK = "shop23"
SHOP23_TIME = "23:00"
SHOP23_CHANNELS = ("lighthouse", "vector")
SHOP23_PRODUCE_SLOT = "shop23-produce-1030"   # 매일 10:30 제작(대기열 1건 → mp4_reviews pending)
SHOP23_PUBLISH_SLOT = "publish-2300-shop"     # 매일 23:00 공개(승인본 하루 1편)


def is_shop23(value) -> bool:
    """mp4_reviews 행(dict) 또는 meta dict 가 등대·벡터 쇼핑 쇼츠(23:00 트랙)인가."""
    if not isinstance(value, dict):
        return False
    if str(value.get("publish_track") or "").strip() == SHOP23_TRACK:
        return True
    meta = value.get("meta")
    if isinstance(meta, dict) and str(meta.get("publish_track") or "").strip() == SHOP23_TRACK:
        return True
    return str(value.get("slot_key") or "").strip().startswith("shop23-")


def next_shop23_publish_at(now: datetime | None = None, reserved=(),
                           lead_min: int = PUBLISH_LEAD_MIN) -> datetime | None:
    """등대·벡터 쇼핑 쇼츠 예약 공개 시각(KST) — 매일 23:00, reserved(이미 예약된 publish_at)는 건너뛴다(하루 1편).

    reserved 에는 지금까지 업로드한 shop23 행의 meta.publish_at(ISO, KST 또는 UTC)을 넘긴다.
    now + lead_min 보다 뒤인 가장 이른 23:00 중 아직 아무도 잡지 않은 슬롯을 돌려준다.
    """
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    earliest = now.astimezone(KST) + timedelta(minutes=max(0, int(lead_min or 0)))
    taken: set[str] = set()
    for item in (reserved or ()):
        text = str(item or "").strip()
        if not text:
            continue
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=KST)
            taken.add(to_publish_at_utc(dt))
        except ValueError:
            taken.add(text)
    hour, minute = (int(x) for x in SHOP23_TIME.split(":"))
    for add in range(0, 60):
        day = earliest.date() + timedelta(days=add)
        cand = datetime(day.year, day.month, day.day, hour, minute, tzinfo=KST)
        if cand < earliest:
            continue
        if to_publish_at_utc(cand) in taken:
            continue
        return cand
    return None


def shop23_publish_at_utc(now: datetime | None = None, reserved=(),
                          lead_min: int = PUBLISH_LEAD_MIN) -> str:
    """YouTube videos.insert `status.publishAt` 값(UTC ISO) — shop23 23:00 빈 슬롯. 없으면 ''."""
    dt = next_shop23_publish_at(now=now, reserved=reserved, lead_min=lead_min)
    return to_publish_at_utc(dt) if dt else ""
