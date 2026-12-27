# -*- coding: utf-8 -*-
"""selfcheck_speaker_broadcast.py — 피클 반복 방송 3종 집 서버 이관(SB) 자체점검 (2026-12-25)

DB·네트워크·외부패키지 없이 `python selfcheck_speaker_broadcast.py` 로 실행한다.
통과 → OK · exit 0, 실패 → 항목 출력 · exit 1
"""
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:  # Windows(cp1252) 콘솔에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_speaker_broadcast as SB  # noqa: E402

KST = timezone(timedelta(hours=9))
checks = []
_orig_wifi_state = SB.wifi_presence_state
SB.wifi_presence_state = lambda *a, **k: None   # 기본 비활성 — 기존 시험은 SmartThings 단독 동작 그대로(서버 .env 와 무관)
# 2026-12-25 WF-3: lab_ops(워커 자식 프로세스)로 돌면 재기동 때 load_env 가 올린 WIFI_PRESENCE_MAC·IP 가
#   물려와 '.env 파일 없음 → 환경변수 폴백' 시험이 오탐 실패한다(206/207) — Wi-Fi 시험 전에 환경변수에서 비운다.
for _wf_env_key in ("WIFI_PRESENCE_MAC", "WIFI_PRESENCE_IP"):
    os.environ.pop(_wf_env_key, None)


def check(name, ok, detail=""):
    checks.append((name, bool(ok), str(detail)[:300] if detail else ""))


class FakeDB:
    """SQL을 기록하고 정해진 응답을 돌려주는 가짜 DB."""

    def __init__(self, pending=None, settings=None, statuses=None, token="", token_error=False,
                 settings_error=False, discard_rows=True, holds=None):
        self.executed = []
        self.pending = pending or []
        self.settings = dict(settings or {})
        self.statuses = dict(statuses or {})
        self.holds = dict(holds or {})
        self.token = token
        self.token_error = token_error
        self.settings_error = settings_error
        self.discard_rows = discard_rows
        self.discarded = []
        self.messages = []
        self.upserts = []

    def q(self, sql):
        s = sql
        self.executed.append(s)
        if "from app_private.settings" in s:
            if self.token_error:
                raise RuntimeError('column "smartthings_api_token" does not exist')
            return [{"t": self.token}]
        if s.startswith("select value::text as v from public.lab_settings where key = "):
            if self.settings_error:
                raise RuntimeError("lab_settings read down")
            m = re.search(r"key = '([^']+)'", s)
            key = m.group(1) if m else ""
            if key in self.settings:
                return [{"v": json.dumps(self.settings[key], ensure_ascii=False)}]
            return []
        if "insert into public.lab_settings" in s:
            m = re.search(r"values \('([^']+)', '(.*?)'::jsonb, now\(\), 'worker'\)", s, re.S)
            key = m.group(1) if m else ""
            raw = m.group(2).replace("''", "'") if m else "null"
            try:
                value = json.loads(raw)
            except ValueError:
                value = None
            self.upserts.append((key, value))
            self.settings[key] = value
            return []
        if "from public.mp4_reviews where status = 'pending'" in s:
            return [{"rows": json.dumps(self.pending, ensure_ascii=False)}]
        if s.startswith("select coalesce(status, '') as s, coalesce(meta->'auto_hold'->>'reason','') as h from public.mp4_reviews where id = "):
            m = re.search(r"id = '([0-9a-f\-]+)'::uuid", s)
            return [{"s": self.statuses.get(m.group(1), "pending"), "h": self.holds.get(m.group(1), "")}] if m else []
        if "update public.mp4_reviews set status = 'discarded'" in s:
            self.discarded.append(s)
            m = re.search(r"id = '([0-9a-f\-]+)'::uuid", s)
            if self.discard_rows and m:  # 실제로 바뀐 행이 있는 것처럼
                self.statuses[m.group(1)] = "discarded"
                return [{"id": m.group(1)}]
            return []
        if "insert into public.messages" in s:
            self.messages.append(s)
            return [{"id": "msg-1"}]
        return []


def _write_env(tmp: Path, text: str) -> Path:
    p = tmp / ".env"
    p.write_text(text, encoding="utf-8")
    return p


def _now(h=12, m=0):
    return datetime(2026, 12, 25, h, m, tzinfo=KST)


# ================================================================ 1) 문구·길이 (빅스비 100자 · "병호 님" · 출근 금지)
sp = SB.approval_speak_text(1)
check("승인 방송 문구 ≤100자", len(sp) <= SB.MAX_SPEAK_CHARS, len(sp))
check("승인 방송 문구 호칭 '병호 님'", sp.startswith("병호 님,") and " 운영 승인 대기" in sp)
check("승인 방송 문구 12건도 ≤100자", len(SB.approval_speak_text(12)) <= SB.MAX_SPEAK_CHARS,
      len(SB.approval_speak_text(12)))

for ev in ("rain_start", "rain_cleared_ride_ok", "danger_weather", "nag_good_weather"):
    t = SB.weather_speak_text(ev, {"temp_c": -3, "wind_kmh": 25})
    check(f"날씨 문구 {ev} ≤100자·호칭", len(t) <= SB.MAX_SPEAK_CHARS and t.startswith("병호 님,"), t)
check("날씨 위험 문구에 기온·바람 숫자", "-3도" in SB.weather_speak_text("danger_weather", {"temp_c": -3, "wind_kmh": 25})
      and "25킬로" in SB.weather_speak_text("danger_weather", {"temp_c": -3, "wind_kmh": 25}))

ok_w = {"temp_c": 3, "wind_kmh": 8, "weather_code": 0, "precip_mm": 0, "precip_prob": 10, "prev_precip_mm": 0}
wet_w = {"temp_c": 3, "wind_kmh": 8, "weather_code": 61, "precip_mm": 1.2, "precip_prob": 80, "prev_precip_mm": 0}
cold_w = {"temp_c": -7, "wind_kmh": 10, "weather_code": 0, "precip_mm": 0, "precip_prob": 0, "prev_precip_mm": 0}
wind_w = {"temp_c": 5, "wind_kmh": 40, "weather_code": 0, "precip_mm": 0, "precip_prob": 0, "prev_precip_mm": 0}
hot_w = {"temp_c": 30, "wind_kmh": 10, "weather_code": 0, "precip_mm": 0, "precip_prob": 0, "prev_precip_mm": 0}
road_w = {"temp_c": 10, "wind_kmh": 10, "weather_code": 0, "precip_mm": 0, "precip_prob": 0, "prev_precip_mm": 0.5}

for slot in ("lunch", "dinner"):
    s_ok, c_ok = SB.commute_texts(slot, ok_w, False)
    check(f"{slot} 운행 가능 — '출근 준비' 문구", "출근 준비" in s_ok and s_ok.startswith("병호 님,") and len(s_ok) <= 100, s_ok)
    for nm, w in (("비", wet_w), ("한파", cold_w), ("강풍", wind_w), ("폭염", hot_w), ("노면 젖음", road_w)):
        s_bad, c_bad = SB.commute_texts(slot, w, False)
        check(f"{slot} {nm} — '출근' 금지", ("출근" not in s_bad) and ("출근" not in c_bad) and len(s_bad) <= 100, s_bad)
    s_off, c_off = SB.commute_texts(slot, ok_w, True)
    check(f"{slot} 휴무일 — '출근' 금지 + 쉬는 날", "출근" not in s_off and "출근" not in c_off and "쉬는 날" in s_off, s_off)
check("강풍 사유 표기", "강풍" in SB.commute_texts("lunch", wind_w, False)[0])
check("폭염 사유 표기", "폭염" in SB.commute_texts("lunch", hot_w, False)[0])
check("노면 젖음 사유 표기", "노면" in SB.commute_texts("lunch", road_w, False)[0])
check("비 사유 표기", "비·눈" in SB.commute_texts("lunch", wet_w, False)[0])

# ================================================================ 2) 운행 판정·날씨 이벤트
base = {"temp_c": 5, "precip_mm": 0, "weather_code": 0, "precip_prob": 0, "wind_kmh": 5}
cw = SB.classify_weather(base)
check("맑음 → ride_ok", cw == {"is_wet": False, "is_danger": False, "ride_ok": True}, cw)
check("기온 27.1 위험", SB.classify_weather(dict(base, temp_c=27.1))["is_danger"])
check("기온 27.0 은 위험 아님", not SB.classify_weather(dict(base, temp_c=27.0))["is_danger"])
check("기온 -5.0 위험", SB.classify_weather(dict(base, temp_c=-5.0))["is_danger"])
check("기온 -4.9 아님", not SB.classify_weather(dict(base, temp_c=-4.9))["is_danger"])
check("바람 36 위험", SB.classify_weather(dict(base, wind_kmh=36.0))["is_danger"])
check("바람 35.9 아님", not SB.classify_weather(dict(base, wind_kmh=35.9))["is_danger"])
check("강수 0.1mm → 젖음", SB.classify_weather(dict(base, precip_mm=0.1))["is_wet"])
check("WMO 51 → 젖음", SB.classify_weather(dict(base, weather_code=51))["is_wet"])
check("강수확률 65 → 젖음", SB.classify_weather(dict(base, precip_prob=65))["is_wet"])
check("맑음 경계(64%) → 안 젖음", not SB.classify_weather(dict(base, precip_prob=64))["is_wet"])
check("위험 날씨는 ride_ok 아님", not SB.classify_weather(dict(base, temp_c=30))["ride_ok"])

dry = {"is_wet": False, "is_danger": False, "ride_ok": True}
wet = {"is_wet": True, "is_danger": False, "ride_ok": False}
dang = {"is_wet": False, "is_danger": True, "ride_ok": False}
check("날씨 이벤트 — 첫 기준선(None)", SB.weather_event({}, dry, _now(9))[0] is None)
check("날씨 이벤트 — 비 시작", SB.weather_event(dry, wet, _now(9))[0] == "rain_start")
check("날씨 이벤트 — 비 그침", SB.weather_event(wet, dry, _now(9))[0] == "rain_cleared_ride_ok")
check("날씨 이벤트 — 위험 진입", SB.weather_event(dry, dang, _now(9))[0] == "danger_weather")
ev, _reason, slot = SB.weather_event(dry, dry, _now(11, 15), [])
check("날씨 이벤트 — 11:15 잔소리 슬롯", ev == "nag_good_weather" and slot == "2026-12-25-11", (ev, slot))
check("날씨 이벤트 — 이미 보낸 슬롯은 다시 없음",
      SB.weather_event(dry, dry, _now(11, 20), ["2026-12-25-11"])[0] is None)
check("날씨 이벤트 — 11:14 은 잔소리 아님", SB.weather_event(dry, dry, _now(11, 14))[0] is None)
check("날씨 이벤트 — 12:00 은 잔소리 아님", SB.weather_event(dry, dry, _now(12, 0))[0] is None)
check("날씨 이벤트 — 17:15 저녁 슬롯", SB.weather_event(dry, dry, _now(17, 15), [])[2] == "2026-12-25-17")
check("날씨 이벤트 — 위험·비 동시면 위험 우선",
      SB.weather_event(dry, {"is_wet": True, "is_danger": True, "ride_ok": False}, _now(9))[0] == "danger_weather")

# ================================================================ 3) 승인건 due·경과 계산
now = _now(12, 0)
old = (now - timedelta(minutes=31)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00")
fresh = (now - timedelta(minutes=20)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00")
items = [{"id": "aaaa1111-0000-0000-0000-000000000000", "created_at": old, "channel": "comma"},
         {"id": "bbbb2222-0000-0000-0000-000000000000", "created_at": fresh, "channel": "commafinds"}]
due = SB.approval_due(items, set(), "present", now)
check("승인건 due — 31분은 포함·20분은 제외", [d["id"][:8] for d in due] == ["aaaa1111"], due)
check("승인건 due — age_min 계산", abs(due[0]["age_min"] - 31.0) < 0.2, due[0]["age_min"])
check("승인건 due — 이미 알린 건 제외", SB.approval_due(items, {"aaaa1111-0000-0000-0000-000000000000"}, "present", now) == [])
check("승인건 due — 외출 중은 빈 목록(피클 담당)", SB.approval_due(items, set(), "away", now) == [])
check("승인건 due — 29분은 아직", SB.approval_due([{"id": "c", "created_at": (now - timedelta(minutes=29)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00")}], set(), "present", now) == [])
# 2026-12-27 C-1/C-2: auto_hold 보류 건은 승인 대기 안내·방송에서 제외
check("C-1 APPROVAL_SQL — pending 이면서 auto_hold reason 이 빈 행만",
      "from public.mp4_reviews where status = 'pending'" in SB.APPROVAL_SQL
      and "and coalesce(meta->'auto_hold'->>'reason','') = ''" in SB.APPROVAL_SQL
      and "coalesce(meta->'auto_hold'->>'reason','') as auto_hold_reason" in SB.APPROVAL_SQL)
check("C-1 due — auto_hold_reason 있는 행 제외", SB.approval_due([dict(items[0], auto_hold_reason="실측 스펙")], set(), "present", now) == [])
check("C-1 due — auto_hold_reason 빈 값은 기존대로 포함", [d["id"][:8] for d in SB.approval_due([dict(items[0], auto_hold_reason="")], set(), "present", now)] == ["aaaa1111"])
check("경과 계산 — +00 형식", abs(SB.parse_age_min(old, now) - 31.0) < 0.2)
check("경과 계산 — Z 형식", abs(SB.parse_age_min(old.replace(" ", "T").replace("+00", "Z"), now) - 31.0) < 0.2)
check("경과 계산 — 깨진 값은 None", SB.parse_age_min("not-a-date", now) is None)

# ================================================================ 4) 출근 준비 슬롯
st_empty = {}
check("출근 슬롯 — 11:25 점심", [d[2] for d in SB.commute_due(st_empty, _now(11, 25))] == ["lunch"])
check("출근 슬롯 — 11:40 끝 경계", [d[2] for d in SB.commute_due(st_empty, _now(11, 40))] == ["lunch"])
check("출근 슬롯 — 11:41 지남", SB.commute_due(st_empty, _now(11, 41)) == [])
check("출근 슬롯 — 11:24 아직", SB.commute_due(st_empty, _now(11, 24)) == [])
check("출근 슬롯 — 17:25 저녁", [d[2] for d in SB.commute_due(st_empty, _now(17, 25))] == ["dinner"])
st_done = {"commute_done": {"2026-12-25": ["lunch"]}}
check("출근 슬롯 — 보낸 슬롯은 제외", SB.commute_due(st_done, _now(11, 30)) == [])

# ================================================================ 5) 눈 검수 파싱·반려 사유
v_ok = SB.parse_eye_verdict('{"verdict":"pass","defect_type":"none","summary":"깨끗"}')
check("눈 검수 파싱 — pass", v_ok and v_ok["verdict"] == "pass")
v_fail = SB.parse_eye_verdict('```json\n{"verdict":"fail","defect_type":"product","summary":"2컷 다른 색상"}\n```')
check("눈 검수 파싱 — 코드펜스 fail/product", v_fail and v_fail["verdict"] == "fail" and v_fail["defect_type"] == "product")
v_edit = SB.parse_eye_verdict('{"verdict":"fail","summary":"자막 잘림"}')
check("눈 검수 파싱 — defect_type 없으면 edit", v_edit and v_edit["defect_type"] == "edit")
check("눈 검수 파싱 — JSON 아님", SB.parse_eye_verdict("결함 없음") is None)
check("눈 검수 파싱 — verdict 이상", SB.parse_eye_verdict('{"verdict":"maybe"}') is None)
c_prod = SB.eye_discard_comment(v_fail)
c_edit = SB.eye_discard_comment(v_edit)
check("반려 사유 — 상품 문제 접두어", c_prod.startswith("상품 문제: 1차 자동 눈 검수 /") and "다른 색상" in c_prod, c_prod)
check("반려 사유 — 편집 문제 접두어", c_edit.startswith("편집 문제: 1차 자동 눈 검수 /") and "자막 잘림" in c_edit, c_edit)
check("눈 검수 프롬프트 4기준", all(k in SB.EYE_PROMPT for k in ("잘렸다", "다른 옵션", "깨진 글자", "오표기")))
try:
    SB.eye_check(Path("/nonexistent/x.mp4"), 10)
    check("눈 검수 — 파일 없으면 예외", False)
except RuntimeError as exc:
    check("눈 검수 — 파일 없으면 예외", "없음" in str(exc), exc)

# ================================================================ 6) 토큰 자동 반영
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    envp = _write_env(tmp, "SUPABASE_PAT=abc\nSMARTTHINGS_API_TOKEN=oldtoken\nGEMINI_API_KEY=xyz\n")
    check("env 읽기", SB.read_env_value("SMARTTHINGS_API_TOKEN", envp) == "oldtoken")
    ok = SB.write_env_value("SMARTTHINGS_API_TOKEN", "newtoken", envp)
    txt = envp.read_text(encoding="utf-8")
    check("env 쓰기 — 해당 줄만 교체", ok and "SMARTTHINGS_API_TOKEN=newtoken" in txt and "SUPABASE_PAT=abc" in txt
          and "GEMINI_API_KEY=xyz" in txt and "oldtoken" not in txt, txt.replace("\n", " | "))
    envp2 = _write_env(tmp / "x", "") if (tmp / "x").mkdir(exist_ok=True) or True else None
    ok2 = SB.write_env_value("SPEAKER_BROADCAST", "1", envp2)
    check("env 쓰기 — 없으면 맨 끝에 추가", ok2 and "SPEAKER_BROADCAST=1" in envp2.read_text(encoding="utf-8"))

os.environ.pop("SMARTTHINGS_API_TOKEN", None)
with tempfile.TemporaryDirectory() as td2:
    os.environ["SPEAKER_ENV_PATH"] = str(Path(td2) / ".env")
    fdb = FakeDB(token="tok-1234567890-abcdef")
    st_t = {"token_sync_at": 0}
    ch = SB.sync_token(fdb, st_t, now_ts=1000.0)
    check("토큰 동기화 — DB 값 → 환경변수", ch and os.environ.get("SMARTTHINGS_API_TOKEN") == "tok-1234567890-abcdef")
    check("토큰 동기화 — worker/.env 에 저장(가짜 경로)", SB.read_env_value("SMARTTHINGS_API_TOKEN") == "tok-1234567890-abcdef")
    check("토큰 동기화 — state 에는 앞 8자만", st_t.get("token_prefix") == "tok-1234"
          and "tok-1234567890-abcdef" not in json.dumps(st_t), st_t)
    n_before = len(fdb.executed)
    ch2 = SB.sync_token(fdb, st_t, now_ts=1010.0)
    check("토큰 동기화 — 5분 안에는 다시 조회 안 함", ch2 is False and len(fdb.executed) == n_before)
    ch3 = SB.sync_token(fdb, st_t, now_ts=2000.0)
    check("토큰 동기화 — 같은 토큰이면 변경 없음", ch3 is False)
    os.environ.pop("SPEAKER_ENV_PATH", None)
fdb_err = FakeDB(token_error=True)
check("토큰 동기화 — 칸 없음(SB-1 전)이면 조용히 건너뜀", SB.sync_token(fdb_err, {}, now_ts=1.0, force=True) is False)
os.environ.pop("SMARTTHINGS_API_TOKEN", None)

# ================================================================ 7) 공유 notified
fdb2 = FakeDB(settings={SB.NOTIFIED_KEY: ["id-1"]})
check("공유 notified 읽기", SB.shared_notified(fdb2) == ["id-1"])
merged = SB.add_shared_notified(fdb2, ["id-2", "id-1"])
check("공유 notified 합치기 — 중복 제거·새 id 뒤", merged == ["id-1", "id-2"], merged)
check("공유 notified upsert SQL", any("insert into public.lab_settings" in s and "speaker.notified_ids" in s for s in fdb2.executed))
big = [f"x{i}" for i in range(SB.NOTIFIED_KEEP + 5)]
cap = SB.add_shared_notified(FakeDB(), big)
check("공유 notified 상한 유지", len(cap) == SB.NOTIFIED_KEEP and cap[-1] == big[-1], len(cap))

# ================================================================ 8) ① 승인건 단계 (스텁)
def _patch(name, fn):
    old_fn = getattr(SB, name)
    setattr(SB, name, fn)
    return old_fn


def _item(rid="aaaa1111-0000-0000-0000-000000000000"):
    return {"id": rid, "channel": "comma", "channel_name": "쉼표의자리", "title": "테스트 상품",
            "created_at": old, "video_url": "https://x/v.mp4", "file_path": "C:/x.mp4",
            "duration_sec": 22.0, "mark_overall": "pass"}


speak_calls = []
orig_presence, orig_speak = SB.st_presence, SB.st_speak
SB.st_presence = lambda *a, **k: "present"
SB.st_speak = lambda text, volume, *a, **k: (speak_calls.append((text, volume)) or True, "ACCEPTED")
orig_eye = SB.eye_check
SB.eye_check = lambda mp4, dur: {"verdict": "pass", "defect_type": "none", "summary": "깨끗"}

d1 = FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []})
s1 = {}
n1 = SB.approval_step(d1, s1, now)
check("승인건 — 눈 검수 통과 → 스피커 70 방송 1건", n1 == 1 and speak_calls and speak_calls[-1][1] == 70
      and speak_calls[-1][0].startswith("병호 님,"), speak_calls)
check("승인건 — 방송 뒤 사내 메신저 기록", len(d1.messages) == 1 and "운영 승인 대기 1건" in d1.messages[0])
check("승인건 — notified 공유 기록", ("speaker.notified_ids", ["aaaa1111-0000-0000-0000-000000000000"]) in d1.upserts, d1.upserts)
check("승인건 — 알림 났으니 다음엔 0건",
      SB.approval_step(d1, s1, now + timedelta(minutes=6)) == 0)

d1h = FakeDB(pending=[dict(_item(), auto_hold_reason="실측 스펙")], settings={SB.NOTIFIED_KEY: []})
speak_calls.clear()
n1h = SB.approval_step(d1h, {}, now)
check("C-1 승인건 — auto_hold 보류 행은 방송 0 · 메신저 0", n1h == 0 and not speak_calls and not d1h.messages)
d1h2 = FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []}, holds={"aaaa1111-0000-0000-0000-000000000000": "실측 스펙"})
speak_calls.clear()
n1h2 = SB.approval_step(d1h2, {}, now)
check("C-1 상태 재확인 — 그새 auto_hold 가 붙은 행은 방송 0", n1h2 == 0 and not speak_calls)

speak_calls.clear()
SB.eye_check = lambda mp4, dur: {"verdict": "fail", "defect_type": "edit", "summary": "자막 잘림"}
d2 = FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []})
n2 = SB.approval_step(d2, {}, now)
check("승인건 — 눈 검수 fail → 방송 0 · discarded 반려", n2 == 0 and len(d2.discarded) == 1 and not speak_calls)
check("승인건 — 반려 SQL 에 사유·reviewed_by·pending 조건",
      "status = 'discarded'" in d2.discarded[0] and "편집 문제: 1차 자동 눈 검수 / 자막 잘림" in d2.discarded[0]
      and "reviewed_by = 'speaker_eye_check'" in d2.discarded[0] and "status = 'pending'" in d2.discarded[0])
check("승인건 — 반려 메시지 1건", len(d2.messages) == 1 and "눈 검수 반려" in d2.messages[0])
check("승인건 — 반려 뒤 notified 기록", any(k == "speaker.notified_ids" for k, _ in d2.upserts))

SB.eye_check = lambda mp4, dur: {"verdict": "pass", "defect_type": "none", "summary": "깨끗"}
d3 = FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []})
n3 = SB.approval_step(d3, {}, now, dry=True)
writes3 = [s for s in d3.executed if s.startswith("update ") or s.startswith("insert ")]
check("승인건 — dry 는 말·쓰기 0", n3 == 0 and not writes3 and not speak_calls, writes3[:1])

d4 = FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []})
SB.st_presence = lambda *a, **k: "away"
n4 = SB.approval_step(d4, {}, now)
check("승인건 — 외출 중은 아무것도 안 함(피클 전화 담당)",
      n4 == 0 and not any("from public.mp4_reviews where status = 'pending'" in s for s in d4.executed))
SB.st_presence = lambda *a, **k: "present"

calls = {"n": 0}


def _eye_boom(mp4, dur):
    calls["n"] += 1
    raise RuntimeError("gemini 429")


SB.eye_check = _eye_boom
d5 = FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []})
st5 = {}
r = [SB.approval_step(d5, st5, now) for _ in range(SB.EYE_ATTEMPTS)]
check("승인건 — 눈 검수 3번 실패 → 방송 보류 메시지", calls["n"] == 3 and
      any("방송 보류" in m for m in d5.messages) and not d5.discarded, [r, len(d5.messages)])
check("승인건 — 3번 실패 뒤 notified 기록(무한 재시도 방지)", any(k == "speaker.notified_ids" for k, _ in d5.upserts))
SB.eye_check = orig_eye

d6 = FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []}, statuses={"aaaa1111-0000-0000-0000-000000000000": "approved"})
speak_calls.clear()
n6 = SB.approval_step(d6, {}, now)
check("승인건 — 그사이 처리됐으면 조용히 기록만", n6 == 0 and not speak_calls and not d6.discarded
      and any(k == "speaker.notified_ids" for k, _ in d6.upserts))

# --- v1.1 (뮤즈 TASK-216 필수 2·3·4) --------------------------------------
SB.eye_check = lambda mp4, dur: {"verdict": "pass", "defect_type": "none", "summary": "깨끗"}
d_se = FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []}, settings_error=True)
speak_calls.clear()
n_se = SB.approval_step(d_se, {}, now)
check("v1.1 공유 notified 조회 실패 → 승인건 단계 중단(방송·쓰기 0)", n_se == 0 and not speak_calls
      and not any(s.startswith("update ") or s.startswith("insert ") for s in d_se.executed), n_se)

d_race = FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []})


def _eye_race(mp4, dur):
    d_race.settings[SB.NOTIFIED_KEY] = ["other-9999"]
    return {"verdict": "pass", "defect_type": "none", "summary": "깨끗"}


SB.eye_check = _eye_race
n_race = SB.approval_step(d_race, {}, now)
check("v1.1 저장 직전 재조회 병합 — 다른 쪽 기록 보존", n_race == 1 and bool(d_race.upserts)
      and "other-9999" in (d_race.upserts[-1][1] or [])
      and "aaaa1111-0000-0000-0000-000000000000" in d_race.upserts[-1][1], d_race.upserts[-1:])

SB.eye_check = lambda mp4, dur: {"verdict": "fail", "defect_type": "edit", "summary": "자막 잘림"}
d0 = FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []}, discard_rows=False)
_speak0 = len(speak_calls)
n0 = SB.approval_step(d0, {}, now)
check("v1.1 반려 UPDATE 0행이면 알림·기록 없음", n0 == 0 and len(d0.discarded) == 1 and not d0.messages
      and not d0.upserts and len(speak_calls) == _speak0)
check("v1.1 반려 UPDATE 에 returning id", "returning id::text as id" in d0.discarded[0])

d_rc = FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []})


def _eye_change(mp4, dur):
    d_rc.statuses["aaaa1111-0000-0000-0000-000000000000"] = "approved"
    return {"verdict": "pass", "defect_type": "none", "summary": "깨끗"}


SB.eye_check = _eye_change
_speak0 = len(speak_calls)
n_rc = SB.approval_step(d_rc, {}, now)
check("v1.1 방송 직전 재확인 — 그사이 처리된 건은 방송 안 함", n_rc == 0 and len(speak_calls) == _speak0
      and any(k == "speaker.notified_ids" for k, _ in d_rc.upserts), speak_calls[-1:])
SB.eye_check = orig_eye

orig_extract = SB.extract_frames
SB.extract_frames = lambda mp4, dur, out, count=5: ["x1.jpg", "x2.jpg"]
with tempfile.TemporaryDirectory() as td_f:
    fake_mp4 = Path(td_f) / "x.mp4"
    fake_mp4.write_bytes(b"0" * 2000)
    try:
        SB.eye_check(fake_mp4, 10.0)
        check("v1.1 컷 4장 미만이면 눈 검수 실패 처리", False)
    except RuntimeError as exc:
        check("v1.1 컷 4장 미만이면 눈 검수 실패 처리", "부족" in str(exc), exc)
SB.extract_frames = orig_extract
check("v1.1 최소 컷수 상수 4", SB.EYE_MIN_FRAMES == 4)
check("EYE_PROMPT 전 채널 표현(뉴스·쇼핑·도표)", "뉴스·쇼핑·도표" in SB.EYE_PROMPT and "다른 회차" in SB.EYE_PROMPT)

# ================================================================ 9) ② 날씨 단계
orig_weather = SB.fetch_weather
SB.fetch_weather = lambda *a, **k: {"temp_c": 3, "precip_mm": 0, "wind_kmh": 8, "weather_code": 0,
                                    "precip_prob": 10, "prev_precip_mm": 0}
speak_calls.clear()
dw1 = FakeDB(settings={})
sw1 = {}
n = SB.weather_step(dw1, sw1, _now(9))
check("날씨 — 첫 기준선은 조용히 저장", n == 0 and sw1.get("weather", {}).get("ride_ok") is True and not speak_calls)

sw2 = {"weather": {"is_wet": True, "is_danger": False, "ride_ok": False}, "nag_slots": []}
n = SB.weather_step(dw1, sw2, _now(9, 30))
check("날씨 — 비 그침 이벤트 → 볼륨 75 방송 1건", n == 1 and speak_calls and speak_calls[-1][1] == 75, speak_calls)
check("날씨 — 이벤트 뒤 상태·메신저", sw2["weather"]["is_wet"] is False and len(dw1.messages) == 1)

speak_calls.clear()
sw3 = {"weather": {"is_wet": False, "is_danger": False, "ride_ok": True}, "nag_slots": []}
dw3 = FakeDB(settings={"system_mode": {"mode": "dev"}})
n = SB.weather_step(dw3, sw3, _now(11, 15))
check("날씨 — 개발 모드면 출동 잔소리 생략", n == 0 and not speak_calls and "2026-12-25-11" in sw3.get("nag_slots", []), sw3.get("nag_slots"))

speak_calls.clear()
sw4 = {"weather": {"is_wet": False, "is_danger": False, "ride_ok": True}, "nag_slots": []}
dw4 = FakeDB(settings={})
n = SB.weather_step(dw4, sw4, _now(11, 15))
check("날씨 — 평상시 11:15 잔소리 방송", n == 1 and speak_calls and "헬멧" in speak_calls[-1][0], speak_calls)
check("날씨 — 잔소리 슬롯 기록", "2026-12-25-11" in sw4.get("nag_slots", []))
speak_calls.clear()
n = SB.weather_step(dw4, sw4, _now(11, 35))
check("날씨 — 같은 슬롯 두 번 안 함", n == 0 and not speak_calls)

speak_calls.clear()
SB.fetch_weather = lambda *a, **k: {"temp_c": 3, "precip_mm": 2.0, "wind_kmh": 8, "weather_code": 61,
                                    "precip_prob": 90, "prev_precip_mm": 2.0}
sw5 = {"weather": {"is_wet": False, "is_danger": False, "ride_ok": True}}
n = SB.weather_step(dw4, sw5, _now(14, 0), dry=True)
check("날씨 — dry 는 말 없음", n == 0 and not speak_calls)
n = SB.weather_step(dw4, sw5, _now(14, 30))
check("날씨 — 비 시작 방송", n == 1 and "비나 눈" in speak_calls[-1][0], speak_calls)

# --- v1.1 (뮤즈 TASK-216 필수 5) ----------------------------------------
SB.fetch_weather = lambda *a, **k: {"temp_c": 3, "precip_mm": 0, "wind_kmh": 8, "weather_code": 0,
                                    "precip_prob": 10, "prev_precip_mm": 0}
check("v1.1 날씨 격자 :15/:45", SB._weather_bucket(_now(11, 15)) == SB._weather_bucket(_now(11, 40))
      and SB._weather_bucket(_now(11, 14)) != SB._weather_bucket(_now(11, 15))
      and SB._weather_bucket(_now(11, 44)) != SB._weather_bucket(_now(11, 45)),
      (SB._weather_bucket(_now(11, 14)), SB._weather_bucket(_now(11, 15))))
check("v1.1 11:15 격자에서 잔소리 조건 충족", SB.weather_event(dry, dry, _now(11, 15), [])[0] == "nag_good_weather")
check("v1.1 어제 슬롯은 오늘 잔소리를 막지 않는다", SB.weather_event(dry, dry, _now(11, 15), ["2026-12-24-11"])[0] == "nag_good_weather")

speak_calls.clear()
sw6 = {"weather": {"is_wet": False, "is_danger": False, "ride_ok": True}, "nag_slots": []}
dw6 = FakeDB(settings={}, settings_error=True)
n = SB.weather_step(dw6, sw6, _now(11, 15))
check("v1.1 상황 게이트 조회 실패 → 잔소리 생략(보수적)", n == 0 and not speak_calls, speak_calls[-1:] if speak_calls else "")

speak_calls.clear()
SB.st_speak = lambda text, volume, *a, **k: (False, "HTTP 401")
sw7 = {"weather": {"is_wet": True, "is_danger": False, "ride_ok": False}}
n = SB.weather_step(dw4, sw7, _now(9, 30))
check("v1.1 날씨 스피커 실패 → 상태 유지(다음 격자 재시도)", n == 0 and sw7["weather"]["is_wet"] is True)
SB.st_speak = lambda text, volume, *a, **k: (speak_calls.append((text, volume)) or True, "ACCEPTED")

orig_http = SB._http_json
SB.fetch_weather = orig_weather
try:
    SB._http_json = lambda *a, **k: {"current": {"temperature_2m": 1.0}}
    SB.fetch_weather(_now(12, 0))
    check("v1.1 Open-Meteo 부분 응답 → 예외(fail-closed)", False)
except RuntimeError as exc:
    check("v1.1 Open-Meteo 부분 응답 → 예외(fail-closed)", "없음" in str(exc), exc)
try:
    SB._http_json = lambda *a, **k: {"current": {"temperature_2m": 1.0, "precipitation": 0.0, "wind_speed_10m": 5.0,
                                                  "weather_code": 0}, "hourly": {}}
    SB.fetch_weather(_now(12, 0))
    check("v1.1 Open-Meteo 시간별 누락 → 예외", False)
except RuntimeError as exc:
    check("v1.1 Open-Meteo 시간별 누락 → 예외", "시간별" in str(exc), exc)
SB._http_json = lambda *a, **k: {
    "current": {"temperature_2m": 2.0, "precipitation": 0.0, "wind_speed_10m": 12.0, "weather_code": 0},
    "hourly": {"time": ["2026-12-25T11:00", "2026-12-25T12:00"], "precipitation_probability": [10, 20],
               "precipitation": [0.5, 0.0]}}
w_ok = SB.fetch_weather(_now(12, 0))
check("v1.1 Open-Meteo 정상 응답 파싱 · 직전 2시간 강수 합", w_ok["temp_c"] == 2.0 and w_ok["precip_prob"] == 20
      and w_ok["prev_precip_mm"] == 0.5, w_ok)
SB._http_json = orig_http

# ================================================================ 10) ③ 출근 준비 단계
SB.fetch_weather = lambda *a, **k: {"temp_c": 3, "precip_mm": 0, "wind_kmh": 8, "weather_code": 0,
                                    "precip_prob": 10, "prev_precip_mm": 0}
speak_calls.clear()
dc1 = FakeDB(settings={})
sc1 = {}
n = SB.commute_step(dc1, sc1, _now(11, 26))
check("출근 준비 — 재실이면 음성+메시지", n == 1 and speak_calls and "출근 준비" in speak_calls[-1][0]
      and len(dc1.messages) == 1, speak_calls)
check("출근 준비 — 오늘 점심 done 기록", sc1.get("commute_done", {}).get("2026-12-25") == ["lunch"], sc1.get("commute_done"))
n = SB.commute_step(dc1, sc1, _now(11, 30))
check("출근 준비 — 같은 슬롯 다시 안 함", n == 0)

speak_calls.clear()
SB.st_presence = lambda *a, **k: "away"
dc2 = FakeDB(settings={})
sc2 = {}
n = SB.commute_step(dc2, sc2, _now(17, 26))
check("출근 준비 — 외출 중이면 음성 없이 메신저만", n == 1 and not speak_calls and len(dc2.messages) == 1)
SB.st_presence = lambda *a, **k: "present"

speak_calls.clear()
dc3 = FakeDB(settings={SB.RIDER_OFF_KEY: ["2026-12-25"]})
n = SB.commute_step(dc3, {}, _now(11, 26))
check("출근 준비 — 휴무일이면 휴식 안내", n == 1 and "출근" not in speak_calls[-1][0] and "쉬는 날" in speak_calls[-1][0], speak_calls)

speak_calls.clear()
dc4 = FakeDB(settings={})
n = SB.commute_step(dc4, {}, _now(11, 26), dry=True)
check("출근 준비 — dry 는 말·메시지 없음", n == 0 and not speak_calls and not dc4.messages)

speak_calls.clear()
SB.fetch_weather = lambda *a, **k: {"temp_c": 3, "precip_mm": 1.0, "wind_kmh": 8, "weather_code": 61,
                                    "precip_prob": 90, "prev_precip_mm": 0}
n = SB.commute_step(FakeDB(settings={}), {}, _now(17, 26))
check("출근 준비 — 비 오면 '출근' 없이 운행 쉬어가기", n == 1 and "출근" not in speak_calls[-1][0], speak_calls)

# --- v1.1 (뮤즈 TASK-216 필수 5) ----------------------------------------
SB.fetch_weather = lambda *a, **k: {"temp_c": 3, "precip_mm": 0, "wind_kmh": 8, "weather_code": 0,
                                    "precip_prob": 10, "prev_precip_mm": 0}
for slot in ("lunch", "dinner"):
    s_un, c_un = SB.commute_texts(slot, ok_w, None)
    check(f"v1.1 {slot} 휴무 미확인(None) → '출근' 없는 중립 문구", "출근" not in s_un and "출근" not in c_un
          and len(s_un) <= 100 and s_un.startswith("병호 님,"), s_un)
speak_calls.clear()
dc_un = FakeDB(settings={}, settings_error=True)
n_un = SB.commute_step(dc_un, {}, _now(11, 26))
check("v1.1 휴무일 조회 실패해도 메신저는 보내고 done 처리(중립 문구)",
      n_un == 1 and len(dc_un.messages) == 1 and "출근" not in speak_calls[-1][0], speak_calls)
SB.fetch_weather = orig_weather
SB.st_presence, SB.st_speak = orig_presence, orig_speak

# ================================================================ 11) tick 스위치·격자 (v1.1: 매 tick .env 재읽기)
with tempfile.TemporaryDirectory() as td:
    envp_t = Path(td) / ".env"
    envp_t.write_text("SPEAKER_BROADCAST=0\n", encoding="utf-8")
    os.environ["SPEAKER_STATE_PATH"] = str(Path(td) / "st.json")
    os.environ["SPEAKER_ENV_PATH"] = str(envp_t)
    os.environ.pop(SB.SWITCH_KEY, None)
    check("v1.1 스위치 — .env 값(0) 읽음", SB.switch_on() is False)
    envp_t.write_text("SPEAKER_BROADCAST=1\n", encoding="utf-8")
    check("v1.1 스위치 — 재기동 없이 .env 변경 즉시 반영", SB.switch_on() is True)
    envp_t.write_text("SPEAKER_BROADCAST=0\n", encoding="utf-8")

    dt0 = FakeDB(token="")
    st0 = {}
    summ = SB.tick(dt0, st0, _now(12, 0))
    check("tick — 스위치 꺼짐이면 승인건·날씨·출근 판정 안 함", bool(summ.get("skipped")) and not any(
        "from public.mp4_reviews where status = 'pending'" in s for s in dt0.executed), summ)
    check("v1.1 tick — 스위치 꺼짐이어도 토큰 동기화는 돈다", any("from app_private.settings" in s for s in dt0.executed))
    check("v1.1 tick — 스위치 상태 기록(OFF)", st0.get("switch") is False)

    envp_t.write_text("SPEAKER_BROADCAST=1\n", encoding="utf-8")
    dt1 = FakeDB(settings={}, token="")
    st_tick = {}
    summ = SB.tick(dt1, st_tick, _now(12, 3))
    check("v1.1 tick — .env ON 이면 다음 tick 부터 송출 경로", summ.get("skipped") == "" and st_tick.get("switch") is True, summ)

    st_dry = {}
    summ = SB.tick(FakeDB(settings={}, token=""), st_dry, _now(12, 3), dry=True)
    check("tick — dry 는 스위치와 무관하게 판정", summ.get("skipped") == "" and st_dry.get("last_approval_bucket") == "2026-12-25 12:00"
          and st_dry.get("last_weather_bucket") == SB._weather_bucket(_now(12, 3)), (summ, st_dry))
    os.environ.pop(SB.SWITCH_KEY, None)
    os.environ.pop("SPEAKER_STATE_PATH", None)
    os.environ.pop("SPEAKER_ENV_PATH", None)

# ================================================================ 11b) v1.1 외부 API 예외·토큰 쓰기 안전
os.environ.pop("SMARTTHINGS_API_TOKEN", None)
orig_http = SB._http_json


def _http_boom(*a, **k):
    raise RuntimeError("HTTP 401 Unauthorized")


SB._http_json = _http_boom
os.environ["SMARTTHINGS_API_TOKEN"] = "dummy-token-123456"
check("v1.1 재실 확인 HTTP 오류 → unknown", SB.st_presence() == "unknown")
ok_sp, why_sp = SB.st_speak("병호 님, 시험", 70)
check("v1.1 스피커 HTTP 오류 → (False, 사유)", ok_sp is False and "401" in why_sp, why_sp)
SB._http_json = orig_http
os.environ.pop("SMARTTHINGS_API_TOKEN", None)
check("토큰 없으면 재실 unknown", SB.st_presence() == "unknown")
ok_nt, why_nt = SB.st_speak("x", 70)
check("토큰 없으면 스피커 (False, 사유)", ok_nt is False and "없음" in why_nt)

with tempfile.TemporaryDirectory() as td3:
    os.environ["SPEAKER_ENV_PATH"] = str(Path(td3) / ".env")
    os.environ.pop("SMARTTHINGS_API_TOKEN", None)
    o_w = SB.write_env_value
    SB.write_env_value = lambda *a, **k: False
    f_wf = FakeDB(token="tok-1234567890-abcdef")
    st_wf = {}
    r_wf = SB.sync_token(f_wf, st_wf, now_ts=5000.0, force=True)
    check("v1.1 .env 저장 실패 → 환경변수 유지·재시도 대상", r_wf is False and os.environ.get("SMARTTHINGS_API_TOKEN") is None, r_wf)
    SB.write_env_value = o_w
    r_wf2 = SB.sync_token(f_wf, st_wf, now_ts=6000.0, force=True)
    check("v1.1 저장 실패 다음 동기화에서 재시도 성공", r_wf2 is True and os.environ.get("SMARTTHINGS_API_TOKEN") == "tok-1234567890-abcdef")
    os.environ.pop("SMARTTHINGS_API_TOKEN", None)

    f_bad = FakeDB(token="bad token\nSMARTTHINGS_API_TOKEN=inject")
    r_bad = SB.sync_token(f_bad, {}, now_ts=7000.0, force=True)
    check("v1.1 토큰 형식 검증 — 공백·개행 거부", r_bad is False and os.environ.get("SMARTTHINGS_API_TOKEN") is None)
    os.environ.pop("SPEAKER_ENV_PATH", None)

check("스위치 상수", SB.SWITCH_KEY == "SPEAKER_BROADCAST" and SB.ENV_KEY == "SMARTTHINGS_API_TOKEN")
check("상수 — 스피커·재실 기기 id", SB.SPEAKER_DEVICE_ID == "8b4b7110-4b07-c532-0435-fa8066cda4f9"
      and SB.PRESENCE_DEVICE_ID == "762394e1-a2b8-449c-90e0-64d6ac046f7f")
check("상수 — 양촌 좌표·볼륨·시간창", (SB.LAT, SB.LON) == (37.6153, 126.6733) and SB.APPROVAL_VOLUME == 70
      and SB.WEATHER_VOLUME == 75 and (SB.WEATHER_START_HOUR, SB.WEATHER_END_HOUR) == (8, 21)
      and SB.APPROVAL_HOME_MIN == 30 and SB.APPROVAL_AWAY_MIN == 60 and (SB.QUIET_START_HOUR, SB.QUIET_END_HOUR) == (7, 23))
check("07시 이전 승인건 방송 없음", SB.approval_step(FakeDB(pending=[_item()]), {}, _now(6, 50)) == 0)

# ================================================================ 12) 배선·SQL
mw_src = (HERE / "messenger_worker.py").read_text(encoding="utf-8")
check("배선 — messenger_worker 가 mw_speaker_broadcast.start_loop 를 부른다",
      "import mw_speaker_broadcast" in mw_src and "mw_speaker_broadcast.start_loop(db)" in mw_src)
sql_files = sorted((HERE.parent / "sql").glob("*speaker_broadcast*.sql"))
sql_text = sql_files[0].read_text(encoding="utf-8") if sql_files else ""
check("SQL — smartthings_api_token 칸 추가(멱등)", bool(sql_files) and "add column if not exists smartthings_api_token" in sql_text,
      [p.name for p in sql_files])
check("SQL — app_private.settings · 되돌리기 주석", "app_private.settings" in sql_text and "drop column" in sql_text)

# ================================================================ 13) Wi-Fi MAC + SmartThings 이중 재실 판정 (WF-1 · 2026-12-25)
check("MAC 정규화 — 하이픈 소문자", SB.normalize_mac("bc-93-07-c8-49-68") == "bc9307c84968")
check("MAC 정규화 — 콜론 대문자·공백", SB.normalize_mac(" BC:93:07:C8:49:68 ") == "bc9307c84968")
check("MAC 정규화 — 구분자 없음", SB.normalize_mac("bc9307c84968") == "bc9307c84968")
check("MAC 정규화 — 형식 이상은 빈 값", SB.normalize_mac("bc-93-07-c8-49") == ""
      and SB.normalize_mac("zz-93-07-c8-49-68") == "" and SB.normalize_mac("") == "")

arp_ko = ("인터페이스: 192.168.0.31 --- 0x5\n  인터넷 주소           물리적 주소           유형\n"
          "  192.168.0.1           11-22-33-44-55-66     동적\n"
          "  192.168.0.32          bc-93-07-c8-49-68     동적\n")
arp_en = ("Interface: 192.168.0.31 --- 0x5\n  Internet Address      Physical Address      Type\n"
          "  192.168.0.1           11-22-33-44-55-66     dynamic\n"
          "  192.168.0.32          BC-93-07-C8-49-68     dynamic\n")
arp_other = ("Interface: 192.168.0.31 --- 0x5\n  Internet Address      Physical Address      Type\n"
             "  192.168.0.1           11-22-33-44-55-66     dynamic\n"
             "  192.168.0.33          bc-93-07-c8-49-69     dynamic\n")
arp_moved = "  192.168.0.77          bc-93-07-c8-49-68     dynamic\n"
arp_linux = "? (192.168.0.32) at bc:93:07:c8:49:68 [ether] on eth0\n"
check("ARP 파싱 — 윈도우 한글 출력", SB.parse_arp_for_mac(arp_ko, "bc9307c84968"))
check("ARP 파싱 — 윈도우 영문·대문자 MAC", SB.parse_arp_for_mac(arp_en, "bc-93-07-c8-49-68"))
check("ARP 파싱 — 리눅스 콜론 형식", SB.parse_arp_for_mac(arp_linux, "bc9307c84968"))
check("ARP 파싱 — IP 가 바뀌어도 MAC 으로 추적", SB.parse_arp_for_mac(arp_moved, "bc9307c84968"))
check("ARP 파싱 — 끝자리 다른 MAC 은 아님", not SB.parse_arp_for_mac(arp_other, "bc9307c84968"))
check("ARP 파싱 — 빈 출력·빈 MAC 은 아님", not SB.parse_arp_for_mac("", "bc9307c84968")
      and not SB.parse_arp_for_mac(arp_ko, ""))

_orig_run_cmd = SB._run_cmd
cmds = []


def _fake_cmd(seq):
    def fn(args, timeout=5):
        cmds.append(list(args))
        return seq.pop(0) if seq else (0, "")
    return fn


cmds.clear()
SB._run_cmd = _fake_cmd([(0, arp_ko)])
check("wifi_mac_seen — ARP 에 있으면 True · ping 없이 arp 1회",
      SB.wifi_mac_seen("bc9307c84968", "192.168.0.32") is True and cmds == [["arp", "-a"]], cmds)
cmds.clear()
SB._run_cmd = _fake_cmd([(0, arp_other), (0, ""), (0, arp_en)])
check("wifi_mac_seen — 없으면 ping 1회 → 다시 ARP 에서 보임 True",
      SB.wifi_mac_seen("bc9307c84968", "192.168.0.32") is True and len(cmds) == 3
      and cmds[0] == ["arp", "-a"] and cmds[1] == SB._ping_cmd("192.168.0.32") and cmds[2] == ["arp", "-a"], cmds)
cmds.clear()
SB._run_cmd = _fake_cmd([(0, arp_en)])
check("wifi_mac_seen — 한 번에 보임(영문·대문자 MAC)은 ping 없이 arp 1회",
      SB.wifi_mac_seen("bc9307c84968", "192.168.0.32") is True and cmds == [["arp", "-a"]], cmds)
check("ping 인자 — 윈도우 ping -n 1 -w 500 IP",
      SB._ping_cmd("192.168.0.32") == (["ping", "-n", "1", "-w", "500", "192.168.0.32"] if os.name == "nt"
                                       else ["ping", "-c", "1", "-W", "1", "192.168.0.32"]), SB._ping_cmd("192.168.0.32"))
cmds.clear()
SB._run_cmd = _fake_cmd([(0, arp_other), (0, ""), (0, arp_other)])
check("wifi_mac_seen — ping 뒤에도 없으면 False", SB.wifi_mac_seen("bc9307c84968", "192.168.0.32") is False
      and len(cmds) == 3, cmds)
SB._run_cmd = _fake_cmd([(1, "")])
check("wifi_mac_seen — arp 명령 실패는 None(확인 불가)", SB.wifi_mac_seen("bc9307c84968", "192.168.0.32") is None)
SB._run_cmd = _fake_cmd([(0, arp_other), (0, ""), (1, "")])
check("wifi_mac_seen — 두 번째 arp 실패도 None", SB.wifi_mac_seen("bc9307c84968", "192.168.0.32") is None)
cmds.clear()
SB._run_cmd = _fake_cmd([(0, arp_other)])
check("wifi_mac_seen — IP 비면 ping 생략·False", SB.wifi_mac_seen("bc9307c84968", "") is False and len(cmds) == 1)
cmds.clear()
SB._run_cmd = _fake_cmd([(0, arp_other)])
check("wifi_mac_seen — IP 형식 이상이면 ping 생략(인자 주입 차단)",
      SB.wifi_mac_seen("bc9307c84968", "192.168.0.32 && calc") is False and len(cmds) == 1)

with tempfile.TemporaryDirectory() as td_w:
    env_w = Path(td_w) / ".env"
    env_w.write_text("WIFI_PRESENCE_MAC=BC-93-07-C8-49-68\nWIFI_PRESENCE_IP=192.168.0.32\n", encoding="utf-8")
    os.environ["SPEAKER_ENV_PATH"] = str(env_w)
    check("wifi_config — .env 에서 MAC(정규화)·IP", SB.wifi_config() == ("bc9307c84968", "192.168.0.32"), SB.wifi_config())
    env_w.write_text("WIFI_PRESENCE_MAC=\nWIFI_PRESENCE_IP=192.168.0.32\n", encoding="utf-8")
    os.environ["WIFI_PRESENCE_MAC"] = "bc-93-07-c8-49-68"
    check("wifi_config — 파일에 빈 MAC 줄이면 꺼짐(환경변수 폴백 안 함)", SB.wifi_config()[0] == "", SB.wifi_config())
    os.environ.pop("WIFI_PRESENCE_MAC", None)
    env_w.write_text("WIFI_PRESENCE_MAC=bc-93-07-c8-49-68\nWIFI_PRESENCE_MAC=\n", encoding="utf-8")
    check("wifi_config — 중복 키는 마지막 줄 우선(뒷줄 빈 값 → 꺼짐)", SB.wifi_config()[0] == "", SB.wifi_config())
    env_w.write_text("WIFI_PRESENCE_MAC=\nWIFI_PRESENCE_MAC=bc-93-07-c8-49-68\n", encoding="utf-8")
    check("wifi_config — 중복 키 마지막 줄 값 우선(켜짐)", SB.wifi_config()[0] == "bc9307c84968", SB.wifi_config())
    env_w.write_bytes(b"\xff\xfe\xfaWIFI_PRESENCE_MAC=bc-93-07-c8-49-68\n")
    check("wifi_config — .env 인코딩이 깨져도 예외 없이 꺼짐", SB.wifi_config() == ("", ""), SB.wifi_config())
    os.environ["WIFI_PRESENCE_MAC"] = "bc-93-07-c8-49-68"
    check("wifi_config — 환경변수에 옛 MAC 이 있어도 인코딩 깨짐 → 꺼짐(되켜지지 않음)",
          SB.wifi_config()[0] == "", SB.wifi_config())
    os.environ.pop("WIFI_PRESENCE_MAC", None)
    env_w.unlink()
    os.environ["WIFI_PRESENCE_MAC"] = "bc:93:07:c8:49:68"
    check("wifi_config — .env 파일 없으면 환경변수 폴백", SB.wifi_config() == ("bc9307c84968", ""), SB.wifi_config())
    os.environ.pop("WIFI_PRESENCE_MAC", None)
    os.environ.pop("SPEAKER_ENV_PATH", None)

SB.wifi_presence_state = _orig_wifi_state
with tempfile.TemporaryDirectory() as td_d:
    env_d = Path(td_d) / ".env"
    env_d.write_text("WIFI_PRESENCE_MAC=bc-93-07-c8-49-68\nWIFI_PRESENCE_IP=192.168.0.32\n", encoding="utf-8")
    os.environ["SPEAKER_ENV_PATH"] = str(env_d)
    sd = {}
    SB._run_cmd = _fake_cmd([(0, arp_other), (0, ""), (0, arp_other)])
    check("wifi_presence — 한 번도 못 본 상태로 없으면 곧바로 False(유예 없음)",
          SB.wifi_presence_state(sd, 1000.0) is False and sd["wifi_presence"]["state"] == "away", sd.get("wifi_presence"))
    cmds.clear()
    SB._run_cmd = _fake_cmd([(0, arp_ko)])
    check("wifi_presence — ARP 에 보이면 True · last_seen 기록", SB.wifi_presence_state(sd, 1020.0) is True
          and sd["wifi_presence"]["last_seen"] == 1020.0 and len(cmds) == 1, sd.get("wifi_presence"))
    check("wifi_presence — TTL 15초 안에는 명령을 다시 부르지 않음(캐시)",
          SB.wifi_presence_state(sd, 1030.0) is True and len(cmds) == 1)
    cmds.clear()
    SB._run_cmd = _fake_cmd([(0, arp_other), (0, ""), (0, arp_other)])
    check("wifi_presence — 잠깐 안 보임(80초)은 유예로 True", SB.wifi_presence_state(sd, 1100.0) is True
          and sd["wifi_presence"]["state"] == "grace", sd.get("wifi_presence"))
    SB._run_cmd = _fake_cmd([(0, arp_other), (0, ""), (0, arp_other)])
    check("wifi_presence — 180초 연속 미확인이면 False(away)", SB.wifi_presence_state(sd, 1200.0) is False
          and sd["wifi_presence"]["state"] == "away", sd.get("wifi_presence"))
    SB._run_cmd = _fake_cmd([(0, arp_ko)])
    check("wifi_presence — 다시 보이면 즉시 True · last_seen 갱신", SB.wifi_presence_state(sd, 1300.0) is True
          and sd["wifi_presence"]["last_seen"] == 1300.0)
    SB._run_cmd = _fake_cmd([(0, arp_other), (0, ""), (0, arp_other)])
    check("wifi_presence — 유예 끝 경계 179초는 True", SB.wifi_presence_state(sd, 1479.0) is True
          and sd["wifi_presence"]["state"] == "grace", sd.get("wifi_presence"))
    SB._run_cmd = _fake_cmd([(0, arp_other), (0, ""), (0, arp_other)])
    check("wifi_presence — 180초 넘는 순간(194초) False", SB.wifi_presence_state(sd, 1494.0) is False)
    SB._run_cmd = _fake_cmd([(0, arp_ko)])
    check("wifi_presence — 다시 보이면 즉시 True", SB.wifi_presence_state(sd, 1600.0) is True)
    SB._run_cmd = _fake_cmd([(1, "")])
    check("wifi_presence — 명령 실패는 None(unknown)", SB.wifi_presence_state(sd, 1700.0) is None
          and sd["wifi_presence"]["state"] == "unknown")
    SB._run_cmd = _fake_cmd([(0, arp_other), (0, ""), (0, arp_other)])
    sd_bad = {"wifi_presence": {"state": "present", "value": True, "last_seen": "어제", "checked_at": "x"}}
    check("wifi_presence — state 시각 값이 깨졌으면 예외 없이 다시 판정(away)",
          SB.wifi_presence_state(sd_bad, 2000.0) is False and sd_bad["wifi_presence"]["state"] == "away", sd_bad)
    SB._run_cmd = _fake_cmd([(0, arp_other), (0, ""), (0, arp_other)])
    sd_future = {"wifi_presence": {"state": "present", "value": True, "last_seen": 5000.0, "checked_at": 0}}
    check("wifi_presence — 미래 last_seen(시계 역행)은 유예 없이 away",
          SB.wifi_presence_state(sd_future, 2100.0) is False and sd_future["wifi_presence"]["state"] == "away", sd_future)
    env_d.write_text("", encoding="utf-8")
    cmds.clear()
    SB._run_cmd = _fake_cmd([])
    check("wifi_presence — .env 비면 None(비활성)·명령 호출 0", SB.wifi_presence_state(sd, 1800.0) is None and len(cmds) == 0)
    os.environ.pop("SPEAKER_ENV_PATH", None)

SB.wifi_presence_state = lambda state, now_ts=None: True
SB.st_presence = lambda *a, **k: "away"
sp = {}
check("presence_now — Wi-Fi True 는 ST away 여도 present", SB.presence_now(sp, now) == "present"
      and sp["presence"]["wifi"] is True and sp["presence"]["st"] == "away", sp.get("presence"))
SB.wifi_presence_state = lambda state, now_ts=None: False
SB.st_presence = lambda *a, **k: "present"
check("presence_now — Wi-Fi False(180초)는 ST present 여도 away", SB.presence_now({}, now) == "away")
SB.wifi_presence_state = lambda state, now_ts=None: None
SB.st_presence = lambda *a, **k: "present"
check("presence_now — Wi-Fi 확인 불가면 기존 SmartThings 그대로(present)", SB.presence_now({}, now) == "present")
SB.st_presence = lambda *a, **k: "away"
check("presence_now — Wi-Fi 확인 불가 + ST away → away", SB.presence_now({}, now) == "away")
SB.st_presence = lambda *a, **k: "unknown"
check("presence_now — 둘 다 불명이면 unknown", SB.presence_now({}, now) == "unknown")


def _wifi_boom(*a, **k):
    raise RuntimeError("state 깨짐")


SB.wifi_presence_state = _wifi_boom
SB.st_presence = lambda *a, **k: "present"
check("presence_now — Wi-Fi 판정이 예외를 던져도 SmartThings 폴백(present)", SB.presence_now({}, now) == "present")
SB.st_presence = lambda *a, **k: "away"
check("presence_now — Wi-Fi 예외 + ST away → away", SB.presence_now({}, now) == "away")

SB.wifi_presence_state = _orig_wifi_state
with tempfile.TemporaryDirectory() as td_z:
    env_z = Path(td_z) / ".env"
    env_z.write_text("SPEAKER_BROADCAST=1\n", encoding="utf-8")
    os.environ["SPEAKER_ENV_PATH"] = str(env_z)
    cmds.clear()
    SB._run_cmd = _fake_cmd([])
    SB.st_presence = lambda *a, **k: "present"
    check("비활성(.env 에 WIFI_PRESENCE_MAC 없음) → SmartThings 단독 100% 동일(명령 0)",
          SB.presence_now({}, now) == "present" and len(cmds) == 0)
    SB.st_presence = lambda *a, **k: "away"
    check("비활성 — SmartThings away 그대로 away", SB.presence_now({}, now) == "away")
    os.environ.pop("SPEAKER_ENV_PATH", None)
SB._run_cmd = _orig_run_cmd

speak_calls.clear()
SB.st_speak = lambda text, volume, *a, **k: (speak_calls.append((text, volume)) or True, "ACCEPTED")
SB.eye_check = lambda mp4, dur: {"verdict": "pass", "defect_type": "none", "summary": "깨끗"}
SB.fetch_weather = lambda *a, **k: {"temp_c": 3, "precip_mm": 0, "wind_kmh": 8, "weather_code": 0,
                                    "precip_prob": 10, "prev_precip_mm": 0}
SB.wifi_presence_state = lambda state, now_ts=None: False
SB.st_presence = lambda *a, **k: "present"
sw_f1 = {"weather": {"is_wet": True, "is_danger": False, "ride_ok": False}, "nag_slots": []}
n_f1 = SB.weather_step(FakeDB(settings={}), sw_f1, _now(9, 30))
check("배선 — Wi-Fi away 면 ST present 여도 날씨 방송 0", n_f1 == 0 and not speak_calls, speak_calls)
SB.wifi_presence_state = lambda state, now_ts=None: True
SB.st_presence = lambda *a, **k: "away"
sw_f2 = {"weather": {"is_wet": True, "is_danger": False, "ride_ok": False}, "nag_slots": []}
n_f2 = SB.weather_step(FakeDB(settings={}), sw_f2, _now(9, 30))
check("배선 — Wi-Fi present 면 ST away 여도 날씨 방송", n_f2 == 1 and speak_calls and speak_calls[-1][1] == 75, speak_calls)
speak_calls.clear()
n_f3 = SB.commute_step(FakeDB(settings={}), {}, _now(11, 26))
check("배선 — Wi-Fi present 면 ST away 여도 출근 준비 음성", n_f3 == 1 and speak_calls
      and "출근 준비" in speak_calls[-1][0], speak_calls)
speak_calls.clear()
SB.wifi_presence_state = lambda state, now_ts=None: False
SB.st_presence = lambda *a, **k: "present"
n_f4 = SB.approval_step(FakeDB(pending=[_item()], settings={SB.NOTIFIED_KEY: []}), {}, now)
check("배선 — Wi-Fi away 면 ST present 여도 승인건 단계 건너뜀", n_f4 == 0 and not speak_calls, n_f4)

sb_src = (HERE / "mw_speaker_broadcast.py").read_text(encoding="utf-8")
check("배선(소스) — 3단계가 presence_now(state, now) · 기존 st_presence 직접 호출 0곳",
      sb_src.count("presence_now(state, now)") == 3 and sb_src.count("presence = st_presence()") == 0
      and sb_src.count('if st_presence() != "present":') == 0,
      (sb_src.count("presence_now(state, now)"), sb_src.count("st_presence()")))
check("CLI — --wifi-check(wifi_state 출력) · WIFI_PRESENCE_MAC/IP 상수", "--wifi-check" in sb_src
      and "wifi_state" in sb_src and SB.WIFI_MAC_KEY == "WIFI_PRESENCE_MAC"
      and SB.WIFI_IP_KEY == "WIFI_PRESENCE_IP" and SB.WIFI_GRACE_SEC == 180)
SB.wifi_presence_state = _orig_wifi_state
SB.st_presence, SB.st_speak, SB.eye_check, SB.fetch_weather = orig_presence, orig_speak, orig_eye, orig_weather

# ================================================================ 출력
bad = [c for c in checks if not c[1]]
if bad:
    print("FAIL (%d건 / %d)" % (len(bad), len(checks)))
    for name, _ok, detail in bad:
        print(" -", name + ((" — " + detail) if detail else ""))
    sys.exit(1)
print("SELFCHECK OK %d/%d" % (len(checks), len(checks)))
sys.exit(0)
