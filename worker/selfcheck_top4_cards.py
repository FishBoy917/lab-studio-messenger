# -*- coding: utf-8 -*-
"""selfcheck_top4_cards.py — 관제실 상단 4개 카드 자동화 · 사무실 탭 숨김 · 기본 탭 트래픽 자체 점검 (2026-12-26 TOP4).

파일 읽기만으로 확인한다(DB·네트워크 없음).
  1) 사무실 탭 숨김 — TAB_FLAGS.office=false · TABS 필터 · 기본 탭 traffic · index 버튼 hidden data-feature=office
     · 백엔드(사무실 화면·채팅·get_office)는 그대로 남아 있는지(삭제 금지)
  2) ② 쿠팡 파트너스 카드 — 자동 집계 불가를 정직하게 '수동 확인' 으로 표시(옛 0원·클릭 수 표시 제거)
  3) ③ 알리 제휴 카드 — 자동 집계 값(주문 건수·정산 상태) 표시 · 외부클릭 표시 제거 · 자동 스냅샷끼리만 증감 비교
  4) ④ SNS 활동 카드 — 스레드=Threads 라이브 실측(미확인/오래됨) · 인스타·유튜브 고정댓글=sns_logs 기록 · 옛 수동 fallback 0
  5) SQL — get_channel_counts() SNS=sns_logs posted 실집계(+ youtube_community 호환 키) · yt_finish_batch 비고 문장 정정
  6) 워커 연결 — mw_partner_stats 상수 · handle_dashboard try/except 연결
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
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


idx = rd("index.html")
tabs = rd("js/tabs.js")
auth = rd("js/auth.js")
main_js = rd("js/main.js")
traffic = rd("js/traffic.js")
tutil = rd("js/traffic-util.js")
core = rd("js/core.js")
data_js = rd("js/data.js")
sql = rd("sql/2026-12-26_1300_top4_cards_auto.sql") if (ROOT / "sql/2026-12-26_1300_top4_cards_auto.sql").is_file() else ""
rh = rd("worker/mw_routine_handlers.py")

# ================================================================ 1) 사무실 탭 숨김 — UI 만, 백엔드 그대로
check("tabs.js TAB_FLAGS office: false", "const TAB_FLAGS = { office: false, dev: false, gems: false, progress: false };" in tabs)
check("tabs.js TABS — flag false 탭은 거른다(.filter) · office 포함 5탭 리터럴 유지",
      '"office", "traffic", "flyer", "week", "mp4"' in tabs and ".filter((t) => TAB_FLAGS[t] !== false);" in tabs)
check("tabs.js 기본 탭 fallback = traffic(사무실 아님)", 'state.tab = TABS.includes(name) ? name : "traffic";' in tabs)
check("index.html 사무실 탭 버튼 hidden data-feature=office",
      'id="tab-btn-office" class="tab" type="button" role="tab" aria-selected="false" data-tab="office" hidden data-feature="office"' in idx)
check("index.html 사무실 탭 버튼이 더 이상 active/aria-selected=true 로 시작하지 않는다",
      'id="tab-btn-office" class="tab active"' not in idx and 'data-tab="office" hidden data-feature="office"' in idx)
check("auth.js 로그인 뒤 기본 탭 = traffic (해시 없을 때)", 'setTab(initialHash.replace(/^#/, "") || "traffic");' in auth)
check("auth.js 옛 #office·#affiliate 해시도 기본 탭(traffic)으로 — setTab 이 TABS 밖 이름을 traffic 으로 바꾼다",
      '|| "office"' not in auth)
check("core.js state.tab 초기값 = traffic", 'tab: "traffic",' in core)
check("백엔드 유지 — 사무실 화면(section id=tab-office) 그대로", '<section id="tab-office" class="tabpane">' in idx)
check("백엔드 유지 — office.js · chat.js 파일 그대로 · get_office RPC 그대로",
      (ROOT / "js/office.js").is_file() and (ROOT / "js/chat.js").is_file()
      and 'supabase.rpc("get_office")' in data_js)
check("tabs.js tab-office 숨김 토글 그대로(재활성화 시 복원)", '$("tab-office").classList.toggle("hidden", state.tab !== "office");' in tabs)
check("main.js tabs v23 · data v70 · traffic v9 · auth v4",
      "import './tabs.js?v=23';" in main_js and "from './data.js?v=70';" in main_js
      and "import './traffic.js?v=9';" in main_js and "import './auth.js?v=4';" in main_js)
check("tabs.js traffic v9 import · auth.js tabs v23 · data v70",
      "import { renderTraffic } from './traffic.js?v=9';" in tabs
      and "import { setTab } from './tabs.js?v=23';" in auth and "from './data.js?v=70';" in auth)

# ================================================================ 2) ② 제휴 수익 카드 (2026-12-31 CD1 — TOP4 쿠팡 파트너스 + 알리 제휴 한 장으로 합침)
check("traffic.js 제휴 수익 카드 — 확정 수익 = 쿠팡 revenue_krw(원) · 0이면 회색, 값 있으면 초록",
      "const cp = partners.coupang || {};" in traffic and "const confirmed = num(cp.revenue_krw);" in traffic
      and 'revEl.textContent = `${confirmed.toLocaleString("ko-KR")}원`;' in traffic
      and 'revEl.classList.toggle("val-ok", confirmed > 0);' in traffic
      and 'revEl.classList.toggle("val-muted", !(confirmed > 0));' in traffic)
check("traffic.js 제휴 수익 카드 — 알리 예상·주문·정산은 작은 보조 줄(예상엔 초록 금지)",
      "const aliSynced = Boolean(al.updated_at);" in traffic
      and '`예상 $${num(al.est_usd).toFixed(2)} · ${num(al.orders)}건 · ${aliSettled > 0 ? `정산 완료 $${aliSettled.toFixed(2)}` : "정산 전"}`' in traffic
      and ': "알리 자동 집계 대기";' in traffic)
check("traffic.js 옛 쿠팡·알리 카드 분리 제거 — tr-coupang·tr-ali·tr-coupang-delta 없음(CD1)",
      '$("tr-coupang")' not in traffic and '$("tr-ali")' not in traffic and "tr-coupang-delta" not in traffic)
check("traffic.js 외부클릭 표시 제거(알리 API에 클릭 없음)",
      "external_clicks" not in traffic and "외부클릭" not in traffic)
check("traffic.js 알리 증감 — 자동 스냅샷끼리만(prevAli.updated_at) · 주문 건수 기준",
      "const prevAli = prevPartners?.aliexpress;" in traffic
      and "if (aliSynced && prevAli && prevAli.updated_at) {" in traffic
      and 'paintPartner("tr-ali-delta", al, prevAli, "orders", [' in traffic)
check("traffic.js 알리 갱신 시각·클릭 없음 안내 title", "알리 주문 자동 집계 · ${kstLabel(al.updated_at)} 갱신" in traffic
      and "외부 클릭 수는 알리 API에 없어 표시하지 않아요" in traffic)
check("traffic.js 주석 — TOP4 3카드 표시 규칙", "2026-12-26 TOP4" in traffic)

# ================================================================ 4) ④ SNS 활동 — sns_logs 실집계 라벨
check("traffic-util.js SNS 카드 = SNS 글 N건(스레드 라이브 포함 합계)", 'set("tr-sns", `SNS 글 ${n(snsMain)}건`' in tutil
      and "const snsMain = liveKnown ? (sns.instagram + sns.threads_live + sns.youtube_community) : sns.total;" in tutil)
check("traffic-util.js SNS 보조 = 인스타·스레드(라이브)·유튜브 고정댓글",
      '`인스타 ${n(sns.instagram)} · ${threadsLiveLabel(sns)} · 유튜브 고정댓글 ${n(sns.youtube_community)}`' in tutil)
check("traffic-util.js '유튜브 커뮤니티' 문구 0 (고정댓글 라벨로 정정)", "유튜브 커뮤니티" not in tutil)
check("traffic-util.js youtube 키 호환(youtube_community ?? youtube)", "Number(s.youtube_community ?? s.youtube ?? 0)" in tutil)
check("traffic-util.js 옛 수동 SNS fallback(15건·인스타 2…) 제거 → 0",
      "sns: { total: 0, instagram: 0, threads: 0, youtube_community: 0, updated_at: null," in tutil
      and "threads_live: null" in tutil and "total: 15, instagram: 2" not in tutil)
check("traffic-util.js 주석 — SNS 는 sns_logs 실집계", "sns_logs 게시 성공 기록을 get_channel_counts() 가 바로 집계한다" in tutil)
check("traffic-util.js 스레드 라이브 라벨 — 라이브/오래됨/미확인 (0 으로 덮지 않는다)",
      'if (sns.threads_live === null) return `스레드 미확인(기록 ${n(sns.threads)})`;' in tutil
      and 'if (sns.threads_live_state === "ok") return `스레드 ${n(sns.threads_live)}(라이브)`;' in tutil
      and 'return `스레드 ${n(sns.threads_live)}(라이브 · 오래됨)`;' in tutil)
check("traffic-util.js 캐시 버프 — import 하는 두 곳(traffic.js·data.js) 모두 ?v=3 (옛 무버전 잔존 0)",
      "from './traffic-util.js?v=3';" in traffic and "from './traffic-util.js?v=3';" in data_js
      and "from './traffic-util.js';" not in traffic and "from './traffic-util.js';" not in data_js)

# ================================================================ 4-1) 2026-12-31 CW/CD1 — 카운터 이름 옆 기준 시점 배지 (트래픽 탭 3장)
TR_GRID = idx.split('class="stat-grid" role="group" aria-label="오늘 현황"')[1].split("stat-legend")[0]
check("CW/CD1 트래픽 카드 3장 배지 — 채널 조회 합계·SNS 활동 = ● 실시간(live) · 제휴 수익 = 어제(prev) · 쿠팡+알리 1장 합침",
      '<div class="stat"><span>채널 조회 합계<b class="stat-when live" title="유튜브 공개 통계를 10분마다 자동으로 받아요">● 실시간</b></span><strong id="tr-views">' in idx
      and '<div class="stat"><span>SNS 활동<b class="stat-when live" title="게시 성공 기록과 스레드 라이브 실측 — 바뀌면 바로 반영돼요">● 실시간</b></span><strong id="tr-sns">' in idx
      and '<div class="stat"><span>제휴 수익<b class="stat-when prev" title="제휴사 화면 확인값 — 어제까지 반영돼요 · 알리는 1~2일 늦게 보일 수 있어요">어제</b></span><strong id="tr-revenue">' in idx
      and 'id="tr-coupang"' not in idx and 'id="tr-ali"' not in idx
      and TR_GRID.count('class="stat"') == 3 and idx.count('<b class="stat-when') == 7)
check("CW/CD1 알리 1~2일 지연 안내 — 제휴 수익 title + 트래픽 범례 + base.css v4(옛 v3 잔존 0)",
      '알리는 1~2일 늦게 보일 수 있어요' in idx
      and '<p class="stat-legend">● 실시간 = 지금 바로 반영 · 어제 = 어제까지 반영된 값(알리 주문은 1~2일 늦게 보일 수 있어요)</p>' in idx
      and 'css/base.css?v=4' in idx and 'css/base.css?v=3' not in idx)

# ================================================================ 5) SQL — get_channel_counts() · yt_finish_batch()
check("SQL 파일 존재 · get_channel_counts 재정의", bool(sql) and "create or replace function public.get_channel_counts()" in sql)
_gc = sql[sql.find("create or replace function public.get_channel_counts()"):] if sql else ""
_gc = _gc[:_gc.find("$$;") + 3] if "$$;" in _gc else _gc     # 함수 본문만(주석·확인 쿼리 제외)
check("SQL get_channel_counts — SNS 를 sns_logs status='posted' 에서 센다",
      "from public.sns_logs" in _gc and "where status = 'posted'" in _gc
      and "count(*) filter (where platform = 'instagram') as instagram" in _gc
      and "count(*) filter (where platform = 'threads') as threads" in _gc
      and "count(*) filter (where platform = 'youtube') as youtube" in _gc
      and "count(*) as total" in _gc and "max(created_at) as updated_at" in _gc, _gc[:160])
check("SQL get_channel_counts — 옛 channel_counts 수동 표 읽지 않는다", "public.channel_counts" not in _gc)
check("SQL get_channel_counts — youtube_community 호환 키 + source sns_logs",
      "'youtube_community', sns.youtube," in _gc and "'source', 'sns_logs'," in _gc and "'youtube', sns.youtube," in _gc)
check("SQL get_channel_counts — 등록 상품 수(commerce_products 활성) 그대로",
      "from public.commerce_products" in _gc and "affiliate_platform = 'coupang'" in _gc
      and "affiliate_platform = 'aliexpress'" in _gc and "'coupang', prod.coupang," in _gc)
check("SQL get_channel_counts — security definer · search_path '' · grant/revoke 그대로",
      "security definer" in _gc and "set search_path = ''" in _gc
      and "revoke all on function public.get_channel_counts() from public;" in sql
      and "grant execute on function public.get_channel_counts() to anon, authenticated;" in sql)
check("SQL channel_counts 표·행은 건드리지 않는다(되돌리기용 · delete 없음)",
      "delete from public.channel_counts" not in sql and "drop table" not in sql.lower())
check("SQL yt_finish_batch 재정의 · 비고 문장 정정(알리 자동 갱신 · 쿠팡 수동 · SNS 자동 기록)",
      "CREATE OR REPLACE FUNCTION app_private.yt_finish_batch()" in sql
      and "알리 제휴 주문 건수·예상 수익은 알리 주문 조회로 09·14·20시 자동 갱신" in sql
      and "쿠팡 파트너스 실적은 승인 전이라 수동 확인입니다" in sql
      and "SNS 활동은 자동 게시 성공 기록(sns_logs)을 바로 셉니다" in sql)
_fn = sql[sql.find("CREATE OR REPLACE FUNCTION app_private.yt_finish_batch()"):] if sql else ""
check("SQL yt_finish_batch 본문 — 옛 '제휴 3사 … API로 받을 수 없어' 문장 0 · 파트너 이월 로직 유지",
      "제휴 3사(인포크·쿠팡·알리)" not in _fn and "v_partners := v_prev->'partners';" in _fn
      and "insert into public.traffic_snapshots" in _fn)
check("SQL 되돌리기·실행 뒤 확인 주석", "되돌리기:" in sql and "실행 뒤 확인(읽기):" in sql)
check("SQL 달러 인용 균형($$ 2 · $function$ 2)", sql.count("$$") == 2 and sql.count("$function$") == 2)

# ================================================================ 6) 워커 연결 — mw_partner_stats · handle_dashboard
ps_path = ROOT / "worker/mw_partner_stats.py"
ps = ps_path.read_text(encoding="utf-8") if ps_path.is_file() else ""
check("mw_partner_stats.py 존재 — method·status 4종·179일·50쪽",
      'METHOD = "aliexpress.affiliate.order.list"' in ps and "WINDOW_DAYS = 179" in ps
      and '"Completed Settlement", "Buyer Confirmed Receipt", "Payment Completed", "Invalid"' in ps
      and "PAGE_SIZE = 50" in ps)
check("mw_partner_stats — fail-safe(실패 시 쓰기 0 · kept_previous)", 'if not fetched.get("ok"):' in ps
      and '"kept_previous": True' in ps)
check("mw_partner_stats — 405 빈 결과 정상 처리", "if code == 405:" in ps and "if res.get(\"empty\"):" in ps)
check("mw_partner_stats — 최신 스냅샷 payload.partners.aliexpress 교체", "'{partners,aliexpress}'" in ps
      and "jsonb_set(coalesce(payload, '{}'::jsonb)" in ps)
check("mw_partner_stats — external_clicks 없음(옛 수동값 제거)", "external_clicks" not in ps)
check("handle_dashboard — sync_aliexpress try/except 연결 · 실패해도 기존 값 유지",
      "from mw_partner_stats import sync_aliexpress" in rh and "ali_sync = sync_aliexpress(db, now)" in rh
      and "알리 제휴 동기화 건너뜀 — 기존 값 유지" in rh)
check("handle_dashboard — note·evidence 에 알리 자동 결과", "알리 자동 ${float(_ali.get('est_usd') or 0):.2f}" in rh
      and '"ali_sync": {"ok": bool(ali_sync.get("ok"))' in rh)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
