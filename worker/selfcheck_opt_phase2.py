# -*- coding: utf-8 -*-
"""selfcheck_opt_phase2.py — ⚡ 2단계 최적화(OPT-2) 자체 점검 (2026-12-30).

DB·네트워크 없음(mock) · 표준 라이브러리만. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A. mw_log_digest — 템플릿 마스킹 · WARN/ERROR 만 버퍼 · 1 SQL upsert · 실패 시 버퍼 복원
  B. mw_core.log — 멀티라인 머리표시(한 줄 ' | ' 연결) + WARN/ERROR 다이제스트 기록
  C. mw_sync — dev-status 반복 로그 억제(같은 현장 판은 1번만)
  D. mw_ops — ops_loop 5분 다이제스트 flush 호출
  E. mw_news_topics_db — 정규화·topic_key·url_hash · news_topics 1 SQL upsert
  F. mw_a1_producer — insert_review 가 topic_key·url_hash 를 기록
  G. mw_routine_handlers — handle_news 가 news_topics DB 동기화를 호출
  H. sql/2026-12-30_optimization_phase2.sql — 인덱스 6 · 표 2 · 컬럼 2 · RPC 3
"""
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_core  # noqa: E402
import mw_log_digest as LD  # noqa: E402
import mw_news_topics_db as NT  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    def __init__(self, fail=False):
        self.sqls = []
        self.fail = fail

    def q(self, sql):
        self.sqls.append(sql)
        if self.fail:
            raise RuntimeError("boom 500")
        return []


def reset_digest():
    with LD._lock:
        LD._buffer.clear()
    LD._last_flush = 0.0


# ====================================================================== A. mw_log_digest
_t = LD.template_of("배포 실패 2026-12-30 10:30:00 id 6cf13f38-ca1e-438e-a956-8eb318a26917 hash abcdef123456 rows 12")
check("A1 템플릿 — 시각·UUID·hex·숫자 마스킹",
      "<ts>" in _t and "<id>" in _t and "<hex>" in _t and not any(ch.isdigit() for ch in _t), _t)
check("A2 템플릿 — 같은 모양의 다른 숫자는 같은 템플릿", LD.template_of("실패 rows 12") == LD.template_of("실패 rows 777"))
check("A3 템플릿 — 공백 정리·160자 제한", len(LD.template_of("x " * 300)) <= 160 and "  " not in LD.template_of("a   b"))
reset_digest()
LD.record("INFO", "무시할 줄 1")
check("A4 INFO 는 버퍼에 안 쌓인다", LD.pending() == 0)
LD.record("WARN", "같은 오류 rows 1")
LD.record("WARN", "같은 오류 rows 2")
LD.record("ERROR", "다른 오류 500")
check("A5 WARN/ERROR 만 쌓이고 같은 템플릿은 합쳐진다", LD.pending() == 2, str(LD.pending()))
_db = FakeDB()
_n = LD.flush(_db, force=True)
_sql = _db.sqls[-1] if _db.sqls else ""
check("A6 flush — 1 SQL upsert(worker_log_digest · jsonb_to_recordset · on conflict)",
      _n == 2 and "insert into public.worker_log_digest" in _sql and "jsonb_to_recordset" in _sql
      and "on conflict (day, level, template) do update" in _sql
      and "hits = public.worker_log_digest.hits + excluded.hits" in _sql, _sql[:200])
check("A7 flush 뒤 버퍼 비움", LD.pending() == 0)
reset_digest()
LD.record("ERROR", "실패 1")
_db2 = FakeDB(fail=True)
_n2 = LD.flush(_db2, force=True)
check("A8 DB 실패 시 0 반환 · 버퍼 유지(다음 주기에 재시도)", _n2 == 0 and LD.pending() == 1)
check("A8b 실패해도 시도 시각 기록 — 15초마다 재시도하지 않고 5분 뒤 재시도", LD.maybe_flush(FakeDB()) == 0 and LD.pending() == 1)
LD._last_flush = 0.0
_db3 = FakeDB()
_n3 = LD.flush(_db3, force=True)
check("A9 재시도 성공", _n3 == 1 and LD.pending() == 0)
reset_digest()
LD.record("WARN", "주기 대기 1")
LD._last_flush = time.time()
check("A10 5분 주기 — maybe_flush 는 주기 전에는 안 올린다", LD.maybe_flush(FakeDB()) == 0 and LD.pending() == 1)
reset_digest()
for _i in range(LD.MAX_TEMPLATES + 30):
    LD.record("WARN", f"서로 다른 오류 {_i}번째")
check("A11 버퍼 템플릿 상한 — 넘으면 '(기타 다수)' 한 칸으로 합침", LD.pending() <= LD.MAX_TEMPLATES + 1, str(LD.pending()))
reset_digest()

# ====================================================================== B. mw_core.log
_tmpf = Path(tempfile.mkdtemp(prefix="opt2_sc_")) / "worker.log"
_old_log = mw_core.LOG_PATH
_old_max = mw_core.LOG_MAX_BYTES
try:
    mw_core.LOG_PATH = _tmpf
    mw_core.LOG_MAX_BYTES = 10_000_000
    reset_digest()
    mw_core.log("INFO", "첫 줄\n둘째 줄\n셋째 줄")
    mw_core.log("WARN", "경고 한 줄")
    _lines = _tmpf.read_text(encoding="utf-8").splitlines()
    check("B1 멀티라인 — 개행을 ' | ' 로 이어 한 줄로 남긴다",
          len(_lines) == 2 and "첫 줄 | 둘째 줄 | 셋째 줄" in _lines[0], str(_lines)[:200])
    check("B2 모든 줄에 타임스탬프 머리표시", all(
        ln[:4].isdigit() and " [" in ln[:25] for ln in _lines), str(_lines)[:200])
    check("B3 WARN 은 다이제스트 버퍼에 쌓인다(INFO 는 안 쌓임)", LD.pending() == 1, str(LD.pending()))
finally:
    mw_core.LOG_PATH = _old_log
    mw_core.LOG_MAX_BYTES = _old_max
    reset_digest()

# ====================================================================== C. mw_sync (소스 검사)
_sync_src = (HERE / "mw_sync.py").read_text(encoding="utf-8")
check("C1 dev-status 반복 로그 억제 — 같은 현장 판은 state 에 남기고 1번만",
      'state.get("deploy_devstatus_skip") != local_stamp' in _sync_src
      and 'state["deploy_devstatus_skip"] = local_stamp' in _sync_src
      and "배포 건너뜀" in _sync_src)

# ====================================================================== D. mw_ops (소스 검사)
_ops_src = (HERE / "mw_ops.py").read_text(encoding="utf-8")
_i = _ops_src.find("def ops_loop")
_j = _ops_src.find("def start_ops_loop")
_loop_src = _ops_src[_i:_j] if _i >= 0 and _j > _i else ""
check("D1 ops_loop 이 mw_log_digest.maybe_flush(db) 를 부른다",
      "from mw_log_digest import maybe_flush" in _loop_src and "maybe_flush(db)" in _loop_src)

# ====================================================================== E. mw_news_topics_db
_n1 = NT.norm_news_title("에너지바우처 신청 31일 마감…복지로 중단 기간에 신청하려면…31일 마감 - 데일리포인트")
check("E1 정규화 — 중간 말줄임은 공백 · 끝 말줄임·언론사 꼬리 제거",
      "…" not in _n1 and "마감 복지로" in _n1 and "데일리포인트" not in _n1, _n1)
check("E2 정규화 — 끝 말줄임만 제거", NT.norm_news_title("제목…") == NT.norm_news_title("제목"))
_k1 = NT.topic_key_of("기초연금 하위 30% 월 38만원 인상")
check("E3 topic_key — md5 32자 · 같은 제목은 같은 키 · 다른 제목은 다른 키",
      len(_k1) == 32 and _k1 == NT.topic_key_of("기초연금 하위 30% 월 38만원 인상")
      and _k1 != NT.topic_key_of("에너지바우처 31일 마감")
      and _k1 == hashlib.md5(NT.norm_news_title("기초연금 하위 30% 월 38만원 인상").encode("utf-8")).hexdigest())
check("E4 url_hash — www.·대소문자·utm_·끝 / 무시 · 기사 번호가 다르면 다른 해시",
      NT.url_hash_of("https://www.DiaryPoint.com/news/articleView.html?idxno=8958&utm_source=x")
      == NT.url_hash_of("http://diarypoint.com/news/articleView.html/?idxno=8958")
      and NT.url_hash_of("https://www.diarypoint.com/news/articleView.html?idxno=8958")
      != NT.url_hash_of("https://www.diarypoint.com/news/articleView.html?idxno=8965")
      and NT.url_hash_of("") == "")
_ts = {"topics": [
    {"channel": "lighthouse", "title": "기초연금 인상", "norm": "기초연금 인상", "tokens": ["기초연금", "인상"],
     "date": "2026-12-29", "status": "queued", "strikes": 0},
    {"channel": "vector", "title": "천룡인 아파트 263곳", "norm": "천룡인 아파트 263곳", "tokens": ["천룡인", "아파트"],
     "date": "2026-12-28", "status": "blocked", "strikes": 1},
    {"channel": "", "title": "빈 채널", "date": "2026-12-30", "status": "queued"},
]}
_db = FakeDB()
_n = NT.sync_topic_state(_db, _ts)
_sql = _db.sqls[-1] if _db.sqls else ""
check("E5 sync_topic_state — 1 SQL · news_topics upsert · first_date 유지·last_date 최대",
      _n == 2 and "insert into public.news_topics" in _sql and "jsonb_to_recordset" in _sql
      and "on conflict (channel, topic_key) do update" in _sql
      and "first_date = least(public.news_topics.first_date, excluded.first_date)" in _sql
      and "last_date = greatest(public.news_topics.last_date, excluded.last_date)" in _sql
      and "status = excluded.status, strikes = excluded.strikes" in _sql, _sql[:200])
_payload = _sql.split("jsonb_to_recordset('", 1)[1].split("'::jsonb)", 1)[0].replace("''", "'") if "jsonb_to_recordset('" in _sql else "[]"
_rows = json.loads(_payload) if _payload.startswith("[") else []
check("E6 페이로드 — 채널 없는 항목 제외 · topic_key=md5(norm) · last_date=항목 date(동기화일로 밀지 않음)",
      len(_rows) == 2 and _rows[0]["topic_key"] == NT.topic_key_from_norm("기초연금 인상")
      and _rows[0]["first_date"] == "2026-12-29" and _rows[0]["last_date"] == "2026-12-29"
      and _rows[1]["strikes"] == 1, str(_rows)[:300])
check("E7 빈 목록 → 0 · SQL 없음", NT.sync_topic_state(FakeDB(), {"topics": []}) == 0)
_db_f = FakeDB(fail=True)
check("E8 DB 실패 → 예외 없이 0(뉴스 계속)", NT.sync_topic_state(_db_f, _ts) == 0 and len(_db_f.sqls) == 1)
# E9 ND-1 의 _norm_news_title 과 같은 규칙인가(표본 코퍼스 대조)
try:
    import mw_routine_handlers as RH  # noqa: E402
    _corpus = [
        "복지로 중단 기간에 에너지바우처 신청하려면…31일 마감 전 방문 접수 방법 - 다이어리포인트",
        "에너지바우처 신청 31일 마감…",
        "에너지바우처 신청 31일 마감...",
        "[연말기획] 기초연금 소득 하위 30% 월 38만원 인상 - 연합뉴스",
        "배달노조, 전국 이륜차 제한 '천룡인 아파트' 263곳 발표",
    ]
    _same = all(NT.norm_news_title(_c) == RH._norm_news_title(_c) for _c in _corpus)
    _keysame = all(NT.topic_key_of(_c) == hashlib.md5(RH._norm_news_title(_c).encode("utf-8")).hexdigest() for _c in _corpus)
except Exception:  # noqa: BLE001
    _same = _keysame = False
check("E9 ND-1 _norm_news_title 과 같은 규칙(표본 5건) · topic_key=md5(ND-1 norm)", _same and _keysame)

# ====================================================================== F. mw_a1_producer (소스 검사)
_prod_src = (HERE / "mw_a1_producer.py").read_text(encoding="utf-8")
check("F1 insert_review — topic_key·url_hash 컬럼과 뉴스 3채널 계산",
      "revision_round, parent_id, revision_note, meta, topic_key, url_hash)" in _prod_src
      and 'in ("lighthouse", "vector", "gakkeum")' in _prod_src
      and "from mw_news_topics_db import topic_key_of as _nk, url_hash_of as _nu" in _prod_src
      and "{lit(_topic_key) if _topic_key else 'null'}, {lit(_url_hash) if _url_hash else 'null'}" in _prod_src)

# ====================================================================== G. mw_routine_handlers (소스 검사)
_rh_src = (HERE / "mw_routine_handlers.py").read_text(encoding="utf-8")
check("G1 handle_news — news_topics DB 동기화 호출(저장 직후)",
      "from mw_news_topics_db import sync_topic_state as _sync_news_topics_db" in _rh_src
      and "_sync_news_topics_db(db, topic_state)" in _rh_src)

# ====================================================================== H. SQL 파일 (정적 검사)
_sql_path = HERE.parent / "sql" / "2026-12-30_optimization_phase2.sql"
_sql_txt = _sql_path.read_text(encoding="utf-8") if _sql_path.exists() else ""
for _idx in ("iot_commands_running_idx", "lab_ops_running_started_idx", "schedule_plan_enabled_runner_idx",
             "mp4_reviews_status_upload_idx", "mp4_reviews_channel_rundate_idx", "schedule_runs_rundate_attempt_idx",
             "news_topics_tokens_gin", "news_topics_first_date_idx", "news_topics_url_hash_idx",
             "mp4_reviews_topic_key_idx", "mp4_reviews_url_hash_idx", "worker_log_digest_day_idx"):
    check("H1 인덱스 " + _idx, ("create index if not exists " + _idx) in _sql_txt)
check("H2 worker_log_digest 표(기본키 day·level·template)", "create table if not exists public.worker_log_digest" in _sql_txt
      and "primary key (day, level, template)" in _sql_txt)
check("H3 news_topics 표(unique channel·topic_key · tokens GIN)", "create table if not exists public.news_topics" in _sql_txt
      and "unique (channel, topic_key)" in _sql_txt and "using gin (tokens)" in _sql_txt)
check("H4 mp4_reviews 컬럼 2개 + 뉴스 3채널 부분 인덱스",
      "add column if not exists topic_key text" in _sql_txt and "add column if not exists url_hash text" in _sql_txt
      and "where channel in ('lighthouse', 'vector', 'gakkeum')" in _sql_txt)
check("H5 RPC ops_triage — 6묶음(schedule_runs·mp4_reviews·sns_logs·video_ledger·news_topics·recent_errors)",
      "create or replace function public.ops_triage(" in _sql_txt
      and all(k in _sql_txt for k in ("'schedule_runs'", "'mp4_reviews'", "'sns_logs'", "'video_ledger'",
                                      "'news_topics'", "'recent_errors'")))
check("H6 RPC news_duplicate_check — news_topics + mp4_reviews · 토큰 3개 겹침",
      "create or replace function public.news_duplicate_check(" in _sql_txt
      and "intersect select unnest(p_tokens)" in _sql_txt and ">= 3" in _sql_txt)
check("H7 RPC news_topic_record — first_date 유지 · blocked 2회 discarded · authenticated 권한 회수",
      "create or replace function public.news_topic_record(" in _sql_txt
      and "first_date = least(t.first_date, excluded.first_date)" in _sql_txt
      and "t.strikes + 1 >= 2 then 'discarded'" in _sql_txt
      and "revoke all on function public.news_topic_record(jsonb) from public, anon, authenticated;" in _sql_txt)
check("H8 멱등(create or replace function 3개)", _sql_txt.count("create or replace function") == 3)
check("H9 날짜 경계 KST 고정 — current_date 기본값 없음",
      "default ((now() at time zone 'Asia/Seoul')::date)" in _sql_txt
      and "current_date" not in _sql_txt.split("create or replace function public.ops_triage", 1)[1].split("$$;", 1)[0]
      and "(now() at time zone 'Asia/Seoul')::date - win.days" in _sql_txt
      and "(now() at time zone 'Asia/Seoul')::date);" in _sql_txt)
check("H10 news_duplicate_check duplicate=같은 채널/공통 기준 · duplicate_any 추가",
      "'duplicate', exists(select 1 from all_hits where channel = p_channel or channel = 'common')" in _sql_txt
      and "'duplicate_any', exists(select 1 from all_hits)" in _sql_txt)

if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
