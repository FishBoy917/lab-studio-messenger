# -*- coding: utf-8 -*-
"""selfcheck_extra_lead30.py — 추가·긴급 편성·수시 채널 승인+30분 예약 공개 + PUBLISH_LEAD_MIN 30분 검증 (2026-12-19)

DB·네트워크·외부패키지 없이 `python selfcheck_extra_lead30.py` 로 실행한다.
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_channel_config as C  # noqa: E402
import mw_publish as P  # noqa: E402
import mw_upload as U  # noqa: E402

KST = timezone(timedelta(hours=9))
FIX = datetime(2026, 12, 19, 17, 55, tzinfo=KST)
fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class _DB:
    def q(self, sql):
        return []


check("lead_min", P.PUBLISH_LEAD_MIN == 30, str(P.PUBLISH_LEAD_MIN))
check("extra_lead_min", getattr(P, "EXTRA_LEAD_MIN", None) == 30, str(getattr(P, "EXTRA_LEAD_MIN", None)))
try:
    check("next_publish_at nyun", P.next_publish_at("nyunkkambbak", now=FIX) == datetime(2026, 12, 20, 12, 0, tzinfo=KST),
          str(P.next_publish_at("nyunkkambbak", now=FIX)))
    # 2027-01-02 STAB-3 — 공개 시간표 09/13/18 동기화: 오늘의 한 장도 09:00 정규 공개 시각(12-19 17:55 → 다음 날 09:00)
    check("next_publish_at gakkeum 09:00", P.next_publish_at("gakkeum", now=FIX) == datetime(2026, 12, 20, 9, 0, tzinfo=KST),
          str(P.next_publish_at("gakkeum", now=FIX)))
    check("next_publish_at vector 13:00", P.next_publish_at("vector", now=FIX) == datetime(2026, 12, 20, 13, 0, tzinfo=KST),
          str(P.next_publish_at("vector", now=FIX)))
    check("next_publish_at lighthouse 18:00", P.next_publish_at("lighthouse", now=FIX) == datetime(2026, 12, 20, 18, 0, tzinfo=KST),
          str(P.next_publish_at("lighthouse", now=FIX)))
    check("NO_REGULAR_SCHEDULE 비었음", tuple(P.NO_REGULAR_SCHEDULE) == (), str(P.NO_REGULAR_SCHEDULE))
    check("next_extra_publish_at", P.next_extra_publish_at(now=FIX) == datetime(2026, 12, 19, 18, 25, tzinfo=KST),
          str(P.next_extra_publish_at(now=FIX)))
    check("is_extra emg", P.is_extra_schedule({"slot_key": "emg-20261219-1800"}) is True)
    check("is_extra meta.emergency", P.is_extra_schedule({"slot_key": "x", "meta": {"emergency": True}}) is True)
    check("is_extra emg+meta", P.is_extra_schedule({"slot_key": "emg-20261219-1800", "meta": {}}) is True)
    check("is_extra normal", P.is_extra_schedule({"slot_key": "publish-1200", "meta": {}}) is False)
    db = _DB()
    got = U.publish_target_at(db, {"channel": "nyunkkambbak", "slot_key": "emg-20261219-1800", "meta": {}}, now=FIX)
    check("target emg", got == datetime(2026, 12, 19, 18, 25, tzinfo=KST), str(got))
    got = U.publish_target_at(db, {"channel": "gakkeum", "slot_key": "", "meta": {}}, now=FIX)
    check("target gakkeum", got == datetime(2026, 12, 19, 18, 25, tzinfo=KST), str(got))
    got = U.publish_target_at(db, {"channel": "comma", "slot_key": "", "meta": {}}, now=FIX)
    # 2026-12-26 정상 운영 — 쇼핑 2채널은 공개 시각표(comma 09:30·18:30 / commafinds 11:30·20:00)
    check("target comma", got == datetime(2026, 12, 19, 18, 30, tzinfo=KST), str(got))
    got = U.publish_target_at(db, {"channel": "commafinds", "slot_key": "", "meta": {}}, now=FIX)
    check("target commafinds", got == datetime(2026, 12, 19, 20, 0, tzinfo=KST), str(got))
    got = U.publish_target_at(db, {"channel": "vector", "slot_key": "shop23-produce-1030",
                                    "meta": {"publish_track": "shop23"}}, now=FIX)
    check("target shop23", got == datetime(2026, 12, 19, 23, 0, tzinfo=KST), str(got))
    got = U.publish_target_at(db, {"channel": "vector", "slot_key": "emg-20261219-1755",
                                    "meta": {"publish_track": "shop23"}}, now=FIX)
    check("target shop23 priority", got == datetime(2026, 12, 19, 23, 0, tzinfo=KST), str(got))
except Exception as e:  # noqa: BLE001
    check("run", False, f"{type(e).__name__}: {e}")

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("OK")
