# -*- coding: utf-8 -*-
"""selfcheck_osmu.py — 2027-01-02 ③ 일상 글 1주제 → 4출력 OSMU (OSMU_MODE=0 기본) 자체점검 · DB/네트워크 없음

① 스위치 OSMU_MODE 기본 0 = OFF
② 하루 1주제 JSON 검증·파싱 (8필드 · key_points 정확히 3줄 · 해시태그 1개)
③ 4출력 변형 — Threads A/B·Instagram 서로 다른 문장 · 링크 0 · 티스토리 제외 · 네이버는 뮤즈 장문화 페이로드
④ Instagram 카드 1080×1350 0원 PIL (오늘의 한 장 템플릿과 분리)
⑤ run_osmu — OFF 면 동작 0 · ON 이면 로그 3건(threads A/B·instagram) + 네이버 페이로드 · 법적 키워드 → pending_review
⑥ run_daily_fill 위임 (OSMU_MODE=1) · 기본 0 이면 기존 경로 그대로
⑦ 원자료함 48h '원자료 대기' 1줄 플래그 · 반응 재배정 최소표본 10건 규칙
통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
"""
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_osmu as O  # noqa: E402
import mw_sns as S  # noqa: E402
from mw_core import KST  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    """lab_settings(sns.daily_fill·osmu.raw_flag) · sns_logs insert 만 응답한다."""

    def __init__(self, fill_on=True):
        self.sqls, self.logs = [], []
        self.fill_on = fill_on

    def q(self, sql):
        self.sqls.append(sql)
        s = sql.strip()
        if "json_agg" in s and "sns.daily_fill" in s:
            return [{"rows": [{"value": {"v": 1, "on": self.fill_on}}]}]
        if "insert into public.sns_logs" in s:
            self.logs.append(s)
            return [{"id": f"log-{len(self.logs)}"}]
        if "insert into public.lab_settings" in s:
            return []
        return []


NOW = datetime(2027, 1, 2, 10, 0, tzinfo=KST)
_CARD_TMP = Path(tempfile.mkdtemp(prefix="osmu_cards_"))      # run_osmu 카드가 worker/state 를 더럽히지 않게
TOPIC = {"date": "2027-01-02", "title": "겨울 원룸 결로 막는 환기 습관",
         "key_points": ["아침·저녁 10분 환기", "빨래는 창가 말리지 않기", "욕실 물기 바로 닦기"],
         "target": "좁은 원룸에 사는 자취생", "conclusion": "환기만 바꿔도 결로가 줄어요",
         "hashtag": "#원룸살림", "image_hint": "winter apartment window condensation", "source": "겨울철 주거 관리 상식"}
TOPIC_JSON = json.dumps(TOPIC, ensure_ascii=False)

# ====================================================================== ① 스위치
os.environ.pop("OSMU_MODE", None)
check("① OSMU_MODE 기본(미설정) = OFF", O.osmu_enabled() is False)
with mock.patch.dict(os.environ, {"OSMU_MODE": "1", "OSMU_CARD_DIR": str(_CARD_TMP)}):
    check("① OSMU_MODE=1 → ON", O.osmu_enabled() is True)
with mock.patch.dict(os.environ, {"OSMU_MODE": "0"}):
    check("① OSMU_MODE=0 → OFF", O.osmu_enabled() is False)
check("① 출력은 4개(티스토리 제외)", O.OSMU_PLATFORMS == ("naver", "threads_a", "threads_b", "instagram")
      and "tistory" not in O.OSMU_PLATFORMS)

# ====================================================================== ② 주제 JSON
check("② 하루 1주제 JSON 필드 8개", set(O.OSMU_TOPIC_FIELDS) == {"date", "title", "key_points", "target", "conclusion",
                                                          "hashtag", "image_hint", "source"})
_ok, _why = O.validate_topic(TOPIC)
check("② 정상 주제 JSON → valid", _ok is True, _why)
_bad = dict(TOPIC); _bad["key_points"] = ["하나", "둘"]
check("② key_points 2줄 → invalid", O.validate_topic(_bad)[0] is False)
_bad = dict(TOPIC); _bad["hashtag"] = "원룸살림"
check("② 해시태그 # 없음 → invalid", O.validate_topic(_bad)[0] is False)
_bad = dict(TOPIC); _bad.pop("source")
check("② 필드 누락 → invalid", O.validate_topic(_bad)[0] is False)
_p = O.parse_topic_json("설명\n```json\n" + TOPIC_JSON + "\n```", date="2027-01-02")
check("② 코드펜스·설명 섞여도 첫 JSON 객체 파싱", isinstance(_p, dict) and _p["hashtag"] == "#원룸살림", str(_p)[:120])
check("② JSON 아님 → None(강제 생성 0)", O.parse_topic_json("주제 없음") is None)

# ====================================================================== ③ 4출력 변형
_v = O.variants(TOPIC)
check("③ 변형 키 = threads_a/threads_b/instagram/naver",
      set(_v) == {"threads_a", "threads_b", "instagram", "naver"})
check("③ 세 문장 서로 다름(복붙 0)",
      len({_v["threads_a"], _v["threads_b"], _v["instagram"]}) == 3)
check("③ Threads 본문 링크 0 · 해시태그 포함",
      "http" not in _v["threads_a"] and "http" not in _v["threads_b"]
      and "#원룸살림" in _v["threads_a"] and "#원룸살림" in _v["threads_b"])
check("③ Instagram 캡션 링크 0 · 프로필 안내",
      "http" not in _v["instagram"] and "프로필" in _v["instagram"])
check("③ 네이버 페이로드 = 뮤즈 장문화(7:3·링크 1개·첫 줄 고지)",
      _v["naver"]["writer"].startswith("뮤즈") and "일상:광고 7:3 체크" in _v["naver"]["rules"]
      and "글당 링크 1개" in _v["naver"]["rules"] and "첫 줄 고지" in _v["naver"]["rules"])
check("③ 법적 키워드 판별 — '종합소득세' True · '욕실 곰팡이' False",
      O.has_legal_risk("종합소득세 신고") is True and O.has_legal_risk("욕실 곰팡이") is False)

# ====================================================================== ④ 인스타 카드
_TMP = Path(tempfile.mkdtemp(prefix="osmu_sc_"))
try:
    _card = O.render_instagram_card(TOPIC, _TMP / "card.jpg")
    _exists = bool(_card) and Path(_card).is_file()
    _size = None
    if _exists:
        try:
            from PIL import Image
            _size = Image.open(_card).size
        except Exception:  # noqa: BLE001
            _size = None
    check("④ Instagram 카드 1080×1350 생성", _exists and tuple(_size or (0, 0)) == (1080, 1350), f"{_card} {_size}")
    check("④ 카드는 오늘의 한 장 함수(mw_pillow_chart) 미사용", "mw_pillow_chart" not in Path(O.__file__).read_text(encoding="utf-8"))
finally:
    shutil.rmtree(_TMP, ignore_errors=True)

# ====================================================================== ⑤ run_osmu
_db0 = FakeDB()
with mock.patch.dict(os.environ, {"OSMU_MODE": "0"}):
    _r0 = O.run_osmu(_db0, NOW)
check("⑤ OSMU_MODE=0 → 아무것도 안 함(로그 0)", _r0.get("skipped") is True and _r0.get("reason") == "switch_off"
      and not _db0.logs)

with mock.patch.dict(os.environ, {"OSMU_MODE": "1", "OSMU_CARD_DIR": str(_CARD_TMP)}), mock.patch.object(S, "_generate", lambda persona, prompt: (TOPIC_JSON, "mock")), \
        mock.patch.object(S, "_recent_topics", lambda db, ch=None: []):
    _db1 = FakeDB()
    _r1 = O.run_osmu(_db1, NOW)
_ev = _r1["evidence"]
check("⑤ ON → sns_logs 3건 기록(threads A · threads B · instagram)", len(_db1.logs) == 3 and len(_ev["created"]) == 3, str(len(_db1.logs)))
check("⑤ threads A = comma · threads B = commafinds",
      all("'comma'" in _db1.logs[0] for _ in [0]) and "'commafinds'" in _db1.logs[1], _db1.logs[0][-200:])
check("⑤ instagram 행 platform='instagram'", "'instagram'" in _db1.logs[2])
check("⑤ kind='daily' · status='pending_review'(사람 게이트 2개)",
      all("'daily'" in s and "'pending_review'" in s for s in _db1.logs)
      and _ev["gates"] == ["legal_fact_check", "image_hallucination_check"])
check("⑤ 4출력 = 네이버(뮤즈)·threads_a·threads_b·instagram", [o["platform"] for o in _ev["outputs"]]
      == ["naver", "threads_a", "threads_b", "instagram"])
check("⑤ 티스토리 출력 0", "tistory" not in json.dumps(_ev, ensure_ascii=False).lower())
check("⑤ 증거에 주제 JSON·모델 기록", _ev["osmu_topic"]["title"] == TOPIC["title"] and _ev["model"] == "mock")

_db1b = FakeDB()
with mock.patch.dict(os.environ, {"OSMU_MODE": "1", "OSMU_CARD_DIR": str(_CARD_TMP)}), mock.patch.object(S, "_generate", lambda persona, prompt: (TOPIC_JSON, "mock")), \
        mock.patch.object(S, "_recent_topics", lambda db, ch=None: []):
    _db1b.q = (lambda db, orig=_db1b.q: (lambda sql: ([{"id": "exists"}] if "osmu_date" in sql and "select id" in sql
                                                       else orig(sql))))(_db1b)
    _r1b = O.run_osmu(_db1b, NOW)
check("⑤ 같은 날 두 번 호출 → already_today(멱등)", _r1b.get("skipped") is True and _r1b.get("reason") == "already_today")

_legal = dict(TOPIC); _legal["title"] = "기초연금 지원금 신청"; _legal["key_points"] = ["지원금 확인", "신청서 작성", "결과 확인"]
with mock.patch.dict(os.environ, {"OSMU_MODE": "1", "OSMU_CARD_DIR": str(_CARD_TMP)}), \
        mock.patch.object(S, "_generate", lambda persona, prompt: (json.dumps(_legal, ensure_ascii=False), "mock")), \
        mock.patch.object(S, "_recent_topics", lambda db, ch=None: []):
    _db2 = FakeDB()
    _r2 = O.run_osmu(_db2, NOW)
check("⑤ 법적 민감 주제(지원금) → gate_legal True · pending_review", _r2["evidence"]["gate_legal"] is True
      and all("'pending_review'" in s for s in _db2.logs))

# ====================================================================== ⑥ run_daily_fill 위임
_db3 = FakeDB()
with mock.patch.dict(os.environ, {"OSMU_MODE": "1", "OSMU_CARD_DIR": str(_CARD_TMP)}), mock.patch.object(S, "_generate", lambda persona, prompt: (TOPIC_JSON, "mock")), \
        mock.patch.object(S, "_recent_topics", lambda db, ch=None: []):
    _r3 = S.run_daily_fill(_db3, NOW)
check("⑥ OSMU_MODE=1 → run_daily_fill 이 run_osmu 로 위임", _r3["evidence"].get("mode") == "osmu" and len(_db3.logs) == 3)

_db4 = FakeDB()
with mock.patch.dict(os.environ, {"OSMU_MODE": "0"}), \
        mock.patch.object(S, "_generate", lambda persona, prompt: ("본문 텍스트입니다.\n질문 한 줄?", "mock")):
    _r4 = S.run_daily_fill(_db4, NOW)
check("⑥ OSMU_MODE=0 → 기존 일상 보충 경로 그대로(accounts 응답)", "accounts" in _r4["evidence"] and "mode" not in _r4["evidence"])

_db6 = FakeDB()
with mock.patch.dict(os.environ, {"OSMU_MODE": "1", "OSMU_CARD_DIR": str(_CARD_TMP)}), \
        mock.patch.object(S, "_generate", lambda persona, prompt: (TOPIC_JSON, "mock")), \
        mock.patch.object(S, "_recent_topics", lambda db, ch=None: list(S.TOPIC_POOL)):
    _r6 = O.run_osmu(_db6, NOW)
check("⑥ 소재 없으면 강제 발행 0 — 후보 0 이면 no_material(로그 0)",
      _r6.get("skipped") is True and _r6.get("reason") == "no_material" and not _db6.logs, str(_r6.get("reason")))

# ====================================================================== ⑦ 원자료함 48h 플래그 · 반응 재배정 기준
_now = datetime(2027, 1, 2, 9, 0, tzinfo=KST)
_rows = [
    {"page_id": "p1", "title": "오래된 대기 행", "status": "원자료 대기", "created_time": (_now - timedelta(hours=49)).isoformat(),
     "archived": False},
    {"page_id": "p2", "title": "최근 대기 행", "status": "원자료 대기", "created_time": (_now - timedelta(hours=5)).isoformat(),
     "archived": False},
    {"page_id": "p3", "title": "발행 완료 행", "status": "발행 완료", "created_time": (_now - timedelta(hours=80)).isoformat(),
     "archived": False},
    {"page_id": "p4", "title": "📌 [운영 지침] 안내", "status": "원자료 대기",
     "created_time": (_now - timedelta(hours=90)).isoformat(), "archived": False},
]
_stale = O.stale_raw_rows(_rows, _now)
check("⑦ 48h 초과 '원자료 대기' 만 1건(지침·발행완료·최근 제외)", len(_stale) == 1 and _stale[0]["page_id"] == "p1", str(_stale))
_db5 = FakeDB()
_res = O.check_blog_raw_status(_db5, _now, rows=_rows)
check("⑦ 1줄 플래그 문구 + 기록", _res["count"] == 1 and "48시간 초과" in _res["line"] and any("osmu.raw_flag" in s for s in _db5.sqls),
      str(_res)[:200])
_res2 = O.check_blog_raw_status(FakeDB(), _now, rows=[])
check("⑦ 오래된 행 없으면 플래그 0", _res2["count"] == 0 and _res2["line"] == "")
check("⑦ 반응 재배정 — 최소 10건·중앙값 초과만", O.reaction_assignment_ok(10, 100, 150) is True
      and O.reaction_assignment_ok(9, 100, 150) is False and O.reaction_assignment_ok(10, 100, 99) is False)
check("⑦ 최소 표본 상수 = 10건 · 14일 창", O.OSMU_MIN_SAMPLES == 10 and O.OSMU_WINDOW_DAYS == 14)

shutil.rmtree(_CARD_TMP, ignore_errors=True)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")

