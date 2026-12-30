# -*- coding: utf-8 -*-
"""selfcheck_sns_live.py — SNS 활동 카운터: Threads 라이브 글 수 실측 + 실시간 구독 복구 (2026-12-30 SNS-LIVE).

파일 읽기 · 가짜 http/DB 로만 확인한다(실제 DB·네트워크·게시 호출 0).
  1) mw_sns_live — 계정 2개 상수 · GET /{uid}/threads 페이지네이션(답글 제외) · 실패는 0 이 아닌 None · 토큰 마스킹
  2) 저장 SQL — 성공은 post_count·measured_at 갱신 / 실패는 post_count·measured_at 을 건드리지 않는다
  3) tick — 최근 확인(LIVE_REFRESH_MIN) 안이면 건너뜀 · force · 성공 기록 0 이면 다시 시도
  4) mw_selfheal.run_once 연결 — [SNS 라이브] try/except
  5) SQL 카드 — sns_live_counts 표·RLS·실시간 출판(sns_logs·commerce_products·sns_live_counts)·get_channel_counts threads_live 키
  6) js/data.js — sns_logs·commerce_products·sns_live_counts 구독 + 5초 디바운스 카운터 재조회 · 옛 channel_counts 구독 제거
  7) js/traffic-util.js — SNS 글 합계(스레드 라이브) · 라이브/오래됨/미확인 라벨 · 0 으로 덮지 않음
  8) 캐시 버전 — data v70 6곳 · traffic v6 3곳 · traffic-util v2 2곳 · index main v87
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import inspect
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
try:  # Windows(cp1252) 콘솔·subprocess 캡처에서도 한글 출력이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def rd(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


KST = timezone(timedelta(hours=9))
import mw_meta_api as MA  # noqa: E402
import mw_sns_live as SL  # noqa: E402

NOW = datetime(2026, 12, 30, 2, 30, 0, tzinfo=KST)
src = rd("worker/mw_sns_live.py")


class FakeDB:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.sns_live_counts" in sql and "count(*) filter (where ok)" in sql:
            return self.rows
        return []


def fake_http(pages):
    calls = []

    def _call(method, url, params=None, **kw):
        calls.append({"method": method, "url": url, "params": dict(params or {})})
        idx = len(calls) - 1
        return pages[idx] if idx < len(pages) else pages[-1]

    return _call, calls


OLD_TOKEN_ENV = os.environ.get("THREADS_TOKEN_COMMA_SEAT")
_orig_threads_token = MA.threads_token
MA.threads_token = lambda channel, state=None: "tok-test"
try:
    # ================================================================ 1) mw_sns_live 상수·정적
    check("1-1 계정 2개 — comma/comma.seat · commafinds/alzzajikgu",
          SL.LIVE_ACCOUNTS == (("comma", "comma.seat"), ("commafinds", "alzzajikgu")), str(SL.LIVE_ACCOUNTS))
    check("1-2 주기 상수 — LIVE_REFRESH_MIN 5 · LIVE_MAX_PAGES 20 · LIVE_STALE_MIN 90(같은 값이 SQL 주석에)",
          SL.LIVE_REFRESH_MIN == 5 and SL.LIVE_MAX_PAGES == 20 and SL.LIVE_STALE_MIN == 90
          and "90분(LIVE_STALE_MIN)" in rd("sql/2026-12-30_0210_sns_live_counts.sql"))
    check("1-3 읽기 전용 GET — fields id,is_reply · is_reply 제외 · 게시 호출 없음",
          '{"fields": "id,is_reply", "limit": str(LIVE_PAGE_LIMIT), "access_token": token}' in src
          and 'not item.get("is_reply")' in src and "POST" not in src and "threads_publish" not in src)
    check("1-4 계정 → 토큰·user id 재사용(mw_meta_api)", "MA.threads_token(channel)" in src
          and "MA.META_ACCOUNTS.get(key)" in src and '"threads_user"' in src)

    # ================================================================ 1b) count_threads_posts 동작
    p1 = {"ok": True, "json": {"data": [{"id": "1"}, {"id": "2"}, {"id": "3", "is_reply": True}],
                               "paging": {"cursors": {"after": "c2"}, "next": "https://graph.threads.com/next"}}}
    p2 = {"ok": True, "json": {"data": [{"id": "4"}, {"id": "5"}]}}
    http, calls = fake_http([p1, p2])
    r = SL.count_threads_posts("comma", http=http, sleep=lambda s: None)
    check("1-5 페이지네이션 — 답글 1건 빼고 최상위 4건 · pages 2 · 2쪽에 after=c2",
          r["ok"] and r["count"] == 4 and r["pages"] == 2 and len(calls) == 2
          and "after" not in calls[0]["params"] and calls[1]["params"].get("after") == "c2", str(r))
    check("1-6 요청은 GET · /{threads_user}/threads (comma=29792375437071670)",
          calls[0]["method"] == "GET" and calls[0]["url"].endswith("/29792375437071670/threads")
          and calls[0]["params"]["access_token"] == "tok-test", str(calls[0])[:160])

    http_fail, _ = fake_http([{"ok": False, "status": 429, "json": {}, "error": "HTTP 429"}])
    r = SL.count_threads_posts("comma", http=http_fail, sleep=lambda s: None)
    check("1-7 API 실패 → ok False · count None (0 으로 덮지 않는다) · error 429",
          r["ok"] is False and r["count"] is None and "429" in r["error"], str(r))

    http_ok, _ = fake_http([p2])
    os.environ["THREADS_TOKEN_COMMA_SEAT"] = "tok-secret-xyz"
    r = SL.count_threads_posts("comma", http=lambda *a, **k: {"ok": False, "error": "bad token tok-secret-xyz"}, sleep=lambda s: None)
    check("1-8 오류 문자열에 토큰 값이 남지 않는다(redacted)",
          r["ok"] is False and "tok-secret-xyz" not in r["error"] and "[redacted]" in r["error"], str(r))
    if OLD_TOKEN_ENV is None:
        os.environ.pop("THREADS_TOKEN_COMMA_SEAT", None)
    else:
        os.environ["THREADS_TOKEN_COMMA_SEAT"] = OLD_TOKEN_ENV

    MA.threads_token = lambda channel, state=None: ""
    r = SL.count_threads_posts("comma", http=http_ok, sleep=lambda s: None)
    check("1-9 토큰 없음 → ok False · missing_token (호출 0)", r["ok"] is False and r["error"] == "missing_token" and r["count"] is None)
    MA.threads_token = lambda channel, state=None: "tok-test"

    loop_page = {"ok": True, "json": {"data": [{"id": "x"}], "paging": {"cursors": {"after": "c"}, "next": "n"}}}
    http_loop, loop_calls = fake_http([loop_page] * 30)
    r = SL.count_threads_posts("comma", http=http_loop, sleep=lambda s: None)
    check("1-10 페이지 상한 — 20쪽에서 멈추고 ok False · too_many_pages (무한 루프 0)",
          r["ok"] is False and r["error"] == "too_many_pages" and r["pages"] == SL.LIVE_MAX_PAGES and len(loop_calls) == 20, str(r))

    # ================================================================ 2) sync_threads_live 저장
    pages_ok = [
        {"ok": True, "json": {"data": [{"id": f"c{i}"} for i in range(37)]}},      # comma 37
        {"ok": True, "json": {"data": [{"id": f"f{i}"} for i in range(19)]}},      # commafinds 19
    ]
    http, calls = fake_http(pages_ok)
    db = FakeDB()
    out = SL.sync_threads_live(db, now=NOW, http=http)
    ins = [s for s in db.sqls if s.startswith("insert into public.sns_live_counts")]
    ok_sql = [s for s in ins if ", true, now(), now(), '', now())" in s]
    check("2-1 성공 2계정 — total 56 · measured 2 · ok True",
          out["ok"] is True and out["total"] == 56 and out["measured"] == 2
          and out["accounts"]["comma"]["count"] == 37 and out["accounts"]["commafinds"]["count"] == 19, str(out))
    check("2-2 성공 SQL — post_count·measured_at 갱신 · ok=true · error='' · (platform,account) upsert",
          len(ok_sql) == 2 and "post_count = excluded.post_count" in ok_sql[0]
          and "measured_at = excluded.measured_at" in ok_sql[0] and "ok = true" in ok_sql[0]
          and "on conflict (platform, account) do update" in ok_sql[0]
          and "values ('threads', 'comma', 'comma.seat', 37, true, now(), now(), '', now())" in ok_sql[0], str(ok_sql[:1])[:300])

    pages_mixed = [
        {"ok": True, "json": {"data": [{"id": f"c{i}"} for i in range(37)]}},
        {"ok": False, "status": 500, "json": {}, "error": "HTTP 500"},
    ]
    http, calls = fake_http(pages_mixed)
    db = FakeDB()
    out = SL.sync_threads_live(db, now=NOW, http=http)
    ins = [s for s in db.sqls if s.startswith("insert into public.sns_live_counts")]
    fail_sql = [s for s in ins if ", 0, false, null, now()," in s]
    check("2-3 한 계정 실패 — 다른 계정은 저장(measured 1) · ok False · 나머지 계정 계속 진행",
          out["ok"] is False and out["measured"] == 1 and out["accounts"]["comma"]["ok"] is True
          and out["accounts"]["commafinds"]["ok"] is False and out["total"] == 37 and len(ins) == 2, str(out))
    check("2-4 실패 SQL — post_count·measured_at 을 건드리지 않는다(0 으로 덮지 않음 · 직전 실측 유지)",
          len(fail_sql) == 1 and "post_count = excluded.post_count" not in fail_sql[0]
          and "measured_at = excluded.measured_at" not in fail_sql[0]
          and "post_count" not in fail_sql[0].split("do update set", 1)[1].split("returning", 1)[0]
          and "measured_at" not in fail_sql[0].split("do update set", 1)[1].split("returning", 1)[0]
          and "values ('threads', 'commafinds', 'alzzajikgu', 0, false, null, now(), 'HTTP 500', now())" in fail_sql[0],
          str(fail_sql[:1])[:300])

    # ================================================================ 3) tick 스로틀
    db = FakeDB(rows=[{"checked_epoch": str(NOW.timestamp() - 60), "ok_rows": 2}])
    http, calls = fake_http(pages_ok)
    out = SL.tick_threads_live(db, now=NOW, http=http)
    check("3-1 최근 확인(60초 전) + 성공 기록 있음 → 건너뜀(http 0회 · tick 만료 전 재조회 0)",
          out.get("skipped") == "fresh" and len(calls) == 0 and len(db.sqls) == 1, str(out))
    db = FakeDB(rows=[{"checked_epoch": str(NOW.timestamp() - 600), "ok_rows": 2}])
    http, calls = fake_http(pages_ok)
    out = SL.tick_threads_live(db, now=NOW, http=http)
    check("3-2 마지막 확인이 10분 전 → 다시 실측(http 2회 · total 56)",
          "skipped" not in out and out.get("total") == 56 and len(calls) == 2, str(out))
    db = FakeDB(rows=[{"checked_epoch": str(NOW.timestamp() - 60), "ok_rows": 0}])
    http, calls = fake_http(pages_ok)
    out = SL.tick_threads_live(db, now=NOW, http=http)
    check("3-3 성공 기록이 0 이면 최근 시도여도 다시 시도(unknown 에서 회복)",
          "skipped" not in out and out.get("ok") is True and len(calls) == 2, str(out))
    db = FakeDB(rows=[{"checked_epoch": str(NOW.timestamp() - 10), "ok_rows": 2}])
    http, calls = fake_http(pages_ok)
    out = SL.tick_threads_live(db, now=NOW, force=True, http=http)
    check("3-4 force=True — 스로틀 무시하고 실측", out.get("total") == 56 and len(calls) == 2, str(out))

    # ================================================================ 4) mw_selfheal 연결
    import mw_selfheal as SH  # noqa: E402
    sh_run = inspect.getsource(SH.run_once)
    check("4-1 mw_selfheal.run_once — tick_threads_live(db, now) + try/except + [SNS 라이브] WARN",
          "from mw_sns_live import tick_threads_live" in sh_run and "tick_threads_live(db, now)" in sh_run
          and "except Exception as error" in sh_run and "[SNS 라이브] 자기정비 점검 오류" in sh_run)
    check("4-2 자기정비 10분 주기(INTERVAL 600) — 개발 모드와 무관하게 같은 자리(토큰 점검 옆)",
          SH.INTERVAL == 600 and sh_run.index("tick_token_refresh(db, now)") < sh_run.index("tick_threads_live(db, now)"))

    # ================================================================ 5) SQL 카드 정적
    sql = rd("sql/2026-12-30_0210_sns_live_counts.sql")
    _gc = sql[sql.find("create or replace function public.get_channel_counts()"):] if "create or replace function public.get_channel_counts()" in sql else ""
    _gc = _gc[:_gc.find("$function$;") + len("$function$;")] if "$function$;" in _gc else _gc
    check("5-1 표 — sns_live_counts · platform/account PK · post_count·ok·measured_at·checked_at·error",
          "create table if not exists public.sns_live_counts" in sql and "primary key (platform, account)" in sql
          and "post_count  integer" in sql and "measured_at timestamptz" in sql
          and "checked_at  timestamptz not null default now()" in sql and "error       text" in sql)
    check("5-2 RLS — 대표 계정만 읽기(authenticated SELECT · is_representative()) · anon 차단",
          "alter table public.sns_live_counts enable row level security" in sql
          and "grant select on table public.sns_live_counts to authenticated" in sql
          and "revoke all on table public.sns_live_counts from anon" in sql
          and "for select to authenticated using (is_representative())" in sql)
    check("5-3 실시간 출판 — sns_logs·commerce_products·sns_live_counts 를 supabase_realtime 에(이미 있으면 건너뜀)",
          sql.count("alter publication supabase_realtime add table public.sns_logs") == 1
          and sql.count("alter publication supabase_realtime add table public.commerce_products") == 1
          and sql.count("alter publication supabase_realtime add table public.sns_live_counts") == 1
          and sql.count("not exists (select 1 from pg_publication_tables") == 3 and "$do$" in sql)
    check("5-4 get_channel_counts — 기존 sns·products 키 유지(sns_logs posted 실집계)",
          "from public.sns_logs" in _gc and "where status = 'posted'" in _gc
          and "'youtube_community', sns.youtube," in _gc and "'source', 'sns_logs'," in _gc
          and "from public.commerce_products" in _gc and "'coupang', prod.coupang," in _gc
          and "security definer" in _gc and "set search_path to ''" in _gc)
    check("5-5 get_channel_counts — threads_live 키(두 계정 미만이면 null) · accounts·expected · at·checked_at·ok·state",
          "'threads_live', case when live.measured_accounts >= 2 then live.threads_live_sum end," in _gc
          and "'threads_live_accounts', live.accounts," in _gc
          and "'threads_live_accounts_expected', 2," in _gc
          and "'threads_live_at', case when live.measured_accounts >= 2 then live.measured_at end," in _gc
          and "'threads_live_checked_at', live.checked_at," in _gc
          and "'threads_live_ok', (live.measured_accounts >= 2 and coalesce(live.all_ok, false))," in _gc
          and "from public.sns_live_counts" in _gc)
    check("5-6 state — unknown(기록 없음) / partial(한 계정만) / ok(둘 다 성공 + 90분 안) / stale(아니면) · measured_at is not null 만 합산",
          "when live.measured_accounts = 0 then 'unknown'" in _gc
          and "when live.measured_accounts < 2 then 'partial'" in _gc
          and "and now() - live.measured_at <= interval '90 minutes' then 'ok'" in _gc and "else 'stale'" in _gc
          and "coalesce(sum(post_count) filter (where measured_at is not null), 0) as threads_live_sum" in _gc
          and "count(*) filter (where measured_at is not null) as measured_accounts" in _gc)
    check("5-6b 부분 합계 차단 — 한 계정만 측정(measured_accounts<2)이면 threads_live null·at null·state partial·ok false (라이브 표시 0)",
          "'threads_live', case when live.measured_accounts >= 2 then live.threads_live_sum end," in _gc
          and "when live.measured_accounts < 2 then 'partial'" in _gc
          and "'threads_live_ok', (live.measured_accounts >= 2 and coalesce(live.all_ok, false))," in _gc
          and "live.measured_accounts > 0 then live.threads_live" not in _gc)
    check("5-6c stale 판정 시각 = 두 계정 중 오래된 쪽(min(measured_at)) — max(measured_at) 기준 잔존 0",
          "min(measured_at) filter (where measured_at is not null) as measured_at" in _gc
          and "max(measured_at) as measured_at" not in _gc
          and "now() - live.measured_at <= interval '90 minutes'" in _gc
          and "'threads_live_at', case when live.measured_accounts >= 2 then live.measured_at end," in _gc)
    check("5-7 권한 그대로 — revoke public · grant execute to anon, authenticated · 달러 인용 균형",
          "revoke all on function public.get_channel_counts() from public;" in sql
          and "grant execute on function public.get_channel_counts() to anon, authenticated;" in sql
          and sql.count("$function$") == 2 and sql.count("$do$") == 2)

    # ================================================================ 6) js/data.js 구독·디바운스
    data = rd("js/data.js")
    check("6-1 실시간 구독 — sns_logs · commerce_products · sns_live_counts → scheduleCountsRefresh",
          'table: "sns_logs" }, scheduleCountsRefresh)' in data
          and 'table: "commerce_products" }, scheduleCountsRefresh)' in data
          and 'table: "sns_live_counts" }, scheduleCountsRefresh)' in data)
    check("6-2 옛 channel_counts 표 구독 제거(더 이상 읽지 않는다)", 'table: "channel_counts"' not in data)
    check("6-3 디바운스 5초 — COUNTS_REFRESH_GAP_MS 5000 · clearTimeout · document.hidden 건너뜀",
          "const COUNTS_REFRESH_GAP_MS = 5000;" in data
          and "export function scheduleCountsRefresh() {\n  if (document.hidden) return;\n  clearTimeout(countsTimer);" in data
          and "const wait = Math.max(150, COUNTS_REFRESH_GAP_MS - (Date.now() - lastCountsRefreshAt));" in data)
    check("6-4 재조회는 get_channel_counts 한 번만(RPC) → state.counts 교체 → renderChannelCounts · 실패 시 직전 값 유지",
          'const { data, error } = await supabase.rpc("get_channel_counts");' in data
          and "if (error || !data) return;" in data
          and "state.counts = data;\n      renderChannelCounts();" in data
          and "from './traffic-util.js?v=2';" in data and "renderChannelCounts } from './traffic-util.js?v=2';" in data)

    # ================================================================ 7) js/traffic-util.js 라이브 표시
    tutil = rd("js/traffic-util.js")
    traffic = rd("js/traffic.js")
    check("7-1 스레드 라이브 문구 — 미확인 / N(라이브) / N(라이브 · 오래됨) (0 으로 덮지 않는다)",
          "export function threadsLiveLabel(sns)" in tutil
          and 'if (sns.threads_live === null) return `스레드 미확인(기록 ${n(sns.threads)})`;' in tutil
          and 'if (sns.threads_live_state === "ok") return `스레드 ${n(sns.threads_live)}(라이브)`;' in tutil
          and 'return `스레드 ${n(sns.threads_live)}(라이브 · 오래됨)`;' in tutil)
    check("7-2 SNS 활동 합계 = 인스타 + 스레드 라이브 + 유튜브 고정댓글 (라이브 없으면 기록 합계)",
          "const snsMain = liveKnown ? (sns.instagram + sns.threads_live + sns.youtube_community) : sns.total;" in tutil
          and 'set("tr-sns", `SNS 글 ${n(snsMain)}건`' in tutil
          and 'set("tr-sns-sub", `인스타 ${n(sns.instagram)} · ${threadsLiveLabel(sns)} · 유튜브 고정댓글 ${n(sns.youtube_community)}`, liveNote);' in tutil)
    check("7-3 옛 표시(자동 게시 N건 · 스레드 누적 threads) 제거 · threads_live_STATE·accounts 사용",
          "자동 게시 ${n(sns.total)}건" not in tutil and "threads_live_state" in tutil
          and "threads_live_accounts" in tutil and 'set("tr-sns-sub", `인스타 ${n(sns.instagram)} · 스레드 ${n(sns.threads)}' not in tutil)
    check("7-4 liveNote — 실측 시각·계정별(@handle N) · 최신 실패/오래됨이면 지난 실측값 유지 안내",
          "Threads 라이브 ${liveAt}" in tutil and "최신 확인 실패·오래됨, 지난 실측값 유지" in tutil
          and "Threads 라이브 실측 기록 없음 — 아직 확인하지 못했어요" in tutil)
    check("7-5 한 계정만 측정(partial) — threads_live null 이면 '미확인(기록 N)' · liveNote 에 한 계정만 확인됨 안내 · 합계는 기록 합계",
          'const liveState = liveKnown ? (rawLiveState === "ok" ? "ok" : "stale") : (rawLiveState === "partial" ? "partial" : "unknown");' in tutil
          and 'sns.threads_live_state === "partial"' in tutil
          and "Threads 라이브 한 계정만 확인됨 — 두 계정 모두 확인되기 전에는 합계를 라이브로 보여주지 않아요" in tutil
          and "스레드 미확인(기록 ${n(sns.threads)})" in tutil)

    # ================================================================ 8) 캐시 버전
    def importers(name):
        pat = re.compile(r"\./" + re.escape(name) + r"\?v=(\d+)")
        return sorted((p.name, int(m.group(1))) for p in (ROOT / "js").glob("*.js") for m in pat.finditer(p.read_text(encoding="utf-8")))

    _d = importers("data.js")
    _t = importers("traffic.js")
    _u = importers("traffic-util.js")
    check("8-1 data.js importers 6곳 v=70 · traffic.js 3곳 v=8 · traffic-util.js 2곳 v=2",
          len(_d) == 6 and all(v == 70 for _, v in _d) and len(_t) == 3 and all(v == 8 for _, v in _t)
          and len(_u) == 2 and all(v == 2 for _, v in _u), f"{_d} {_t} {_u}")
    check("8-2 index.html main.js v=90 · 옛 버전 잔존 0(v69·traffic v5·v6·v7·traffic-util v1)",
          "./js/main.js?v=90" in rd("index.html") and "data.js?v=69" not in "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "js").glob("*.js"))
          and "traffic.js?v=5" not in "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "js").glob("*.js"))
          and "traffic.js?v=6" not in "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "js").glob("*.js"))
          and "traffic.js?v=7" not in "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "js").glob("*.js"))
          and "traffic-util.js?v=1" not in "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "js").glob("*.js")))
finally:
    MA.threads_token = _orig_threads_token

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
