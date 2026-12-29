-- ============================================================================
-- 📊 관제실 'SNS 활동' 카드 — 스레드 숫자를 Threads 실제 라이브 글 수로 (2026-12-30 SNS-LIVE · SQL-1)
--
--   대표님 승인(2026-12-30 02:02 KST): "SNS 활동 카운터의 스레드 숫자를 실제 라이브 글 수(Threads API 실측, 0원)로
--   바꾸고, 실시간 구독 버그와 유령 1행까지 마크·뮤즈 합의 → Fast Path로 수정해 주세요."
--   진단 원본: reports/2026-12-29-관제실-카운터-미갱신-진단-읽기전용.md
--
--   이 파일이 하는 일(멱등 — 두 번 실행해도 같다):
--     1) public.sns_live_counts 표 신규 — Threads 계정별 실제 라이브 글 수 실측값(워커 mw_sns_live 가 저장).
--          · 행 = platform 'threads' × account('comma'=@comma.seat · 'commafinds'=@alzzajikgu) 2행
--          · post_count = 마지막 성공 실측 글 수 · measured_at = 그 성공 시각
--          · ok = 최신 확인 성공 여부 · checked_at = 최신 확인 시각 · error = 최신 실패 사유
--          · 실패 때 워커는 post_count·measured_at 을 건드리지 않는다(0 으로 덮지 않는다 — 직전 실측 유지).
--     2) 실시간 구독 복구 — supabase_realtime 출판에 public.sns_logs · public.commerce_products ·
--          public.sns_live_counts 를 더한다(이미 들어 있는 표는 건너뛴다). 관제실이 이 표들의 변경을 push 로 받아
--          get_channel_counts() 를 디바운스(5초) 재조회한다.
--          + sns_live_counts 는 대표 계정만 읽게 RLS 정책(is_representative()) · authenticated SELECT.
--     3) public.get_channel_counts() 교체 — 기존 sns 키(인스타·스레드(기록)·유튜브·total…)는 그대로 두고
--          Threads 라이브 실측 키를 더한다:
--            · threads_live          = 두 계정 모두 측정됐을 때만 합계(measured_accounts >= 2) — 아니면 null(0 아님 · 부분 합계를 라이브로 보여 주지 않는다)
--            · threads_live_accounts = [{account, handle, count, ok, measured_at, checked_at}, ...]
--            · threads_live_accounts_expected = 2 (기대 계정 수 — 스레드 계정 @comma.seat · @alzzajikgu)
--            · threads_live_at       = 두 계정 모두 측정됐을 때의 **가장 오래된 쪽(min(measured_at)) 실측 시각**(stale 90분 판정 기준) · threads_live_checked_at = 마지막 확인 시도 시각
--            · threads_live_ok       = 두 계정 모두 측정됐고(measured_accounts >= 2) 최신 확인도 모두 성공
--            · threads_live_state    = 'unknown'(실측 기록 없음) | 'partial'(한 계정만 측정 — 합계 없음)
--                                    | 'ok'(두 계정 + 두 계정 중 오래된 실측이 90분 안) | 'stale'(한 계정이라도 최신 확인 실패 또는 오래된 실측이 90분(LIVE_STALE_MIN) 초과)
--
--   적용: Supabase SQL 1회 실행(멱등 — create if not exists / create or replace / 출판 표 존재 확인).
--   되돌리기:
--     1) get_channel_counts() — sql/2026-12-26_1300_top4_cards_auto.sql 의 정의 재실행
--     2) 실시간 출판 — alter publication supabase_realtime drop table public.sns_live_counts;
--        (sns_logs·commerce_products 는 구독 버그 수정분 — 되돌리면 자동 갱신이 끊긴다)
--     3) 표 — drop table public.sns_live_counts; (관제실 threads_live 가 null 이 되어 화면은 '미확인'으로 보인다)
--   실행 뒤 확인(읽기):
--     select public.get_channel_counts()->'sns'->>'threads_live' as threads_live,
--            public.get_channel_counts()->'sns'->>'threads_live_state' as state;
--     select account, handle, post_count, ok, measured_at, checked_at, error
--       from public.sns_live_counts order by account;
--     select tablename from pg_publication_tables
--      where pubname = 'supabase_realtime' and tablename in ('sns_logs', 'commerce_products', 'sns_live_counts');
-- ============================================================================

-- 1) Threads 라이브 글 수 실측 표
create table if not exists public.sns_live_counts (
  platform    text        not null check (platform in ('threads')),
  account     text        not null,
  handle      text        not null default '',
  post_count  integer     not null default 0 check (post_count >= 0),
  ok          boolean     not null default false,
  measured_at timestamptz,
  checked_at  timestamptz not null default now(),
  error       text        not null default '',
  updated_at  timestamptz not null default now(),
  primary key (platform, account)
);

comment on table public.sns_live_counts is
  'Threads 실제 라이브 글 수 실측값(계정별 1행 · 워커 mw_sns_live 가 10분 주기로 갱신 · get_channel_counts() 가 읽는다)';

-- 2) 대표 계정만 읽는다(관제실 실시간 구독은 authenticated SELECT 정책이 있어야 push 가 온다)
alter table public.sns_live_counts enable row level security;
revoke all on table public.sns_live_counts from public;
revoke all on table public.sns_live_counts from anon;
grant select on table public.sns_live_counts to authenticated;
drop policy if exists sns_live_counts_representative_read on public.sns_live_counts;
create policy sns_live_counts_representative_read on public.sns_live_counts
  for select to authenticated using (is_representative());

-- 3) 실시간 구독 복구 — 관제실 카운터가 읽는 표 3개를 supabase_realtime 출판에 더한다(이미 있으면 건너뜀)
do $do$
begin
  if not exists (select 1 from pg_publication_tables
                 where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'sns_logs') then
    alter publication supabase_realtime add table public.sns_logs;
  end if;
  if not exists (select 1 from pg_publication_tables
                 where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'commerce_products') then
    alter publication supabase_realtime add table public.commerce_products;
  end if;
  if not exists (select 1 from pg_publication_tables
                 where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'sns_live_counts') then
    alter publication supabase_realtime add table public.sns_live_counts;
  end if;
end
$do$;

-- 4) get_channel_counts() — Threads 라이브 실측 키 추가(기존 sns 키·products 키 그대로)
create or replace function public.get_channel_counts()
returns jsonb
language sql
stable
security definer
set search_path to ''
as $function$
  with prod as (
    select
      count(*) filter (where active and affiliate_platform = 'coupang') as coupang,
      count(*) filter (where active and affiliate_platform = 'aliexpress') as aliexpress,
      max(updated_at) filter (where active) as updated_at
    from public.commerce_products
  ),
  sns as (
    select
      count(*) filter (where platform = 'instagram') as instagram,
      count(*) filter (where platform = 'threads') as threads,
      count(*) filter (where platform = 'youtube') as youtube,
      count(*) as total,
      max(created_at) as updated_at
    from public.sns_logs
    where status = 'posted'
  ),
  live as (
    select
      count(*) filter (where measured_at is not null) as measured_accounts,
      coalesce(sum(post_count) filter (where measured_at is not null), 0) as threads_live_sum,
      bool_and(ok) filter (where measured_at is not null) as all_ok,
      min(measured_at) filter (where measured_at is not null) as measured_at,   -- 두 계정 중 오래된 실측 시각 — stale(90분) 판정·threads_live_at 기준
      max(checked_at) as checked_at,
      coalesce(jsonb_agg(jsonb_build_object(
        'account', account,
        'handle', handle,
        'count', post_count,
        'ok', ok,
        'measured_at', measured_at,
        'checked_at', checked_at
      ) order by account) filter (where measured_at is not null), '[]'::jsonb) as accounts
    from public.sns_live_counts
    where platform = 'threads'
  )
  select jsonb_build_object(
    'products', jsonb_build_object(
      'coupang', prod.coupang,
      'aliexpress', prod.aliexpress,
      'updated_at', prod.updated_at
    ),
    'sns', jsonb_build_object(
      'instagram', sns.instagram,
      'threads', sns.threads,
      'youtube', sns.youtube,
      'youtube_community', sns.youtube,
      'total', sns.total,
      'source', 'sns_logs',
      'updated_at', sns.updated_at,
      'threads_live', case when live.measured_accounts >= 2 then live.threads_live_sum end,
      'threads_live_accounts', live.accounts,
      'threads_live_accounts_expected', 2,
      'threads_live_at', case when live.measured_accounts >= 2 then live.measured_at end,
      'threads_live_checked_at', live.checked_at,
      'threads_live_ok', (live.measured_accounts >= 2 and coalesce(live.all_ok, false)),
      'threads_live_state', case
        when live.measured_accounts = 0 then 'unknown'
        when live.measured_accounts < 2 then 'partial'
        when coalesce(live.all_ok, false) and live.measured_at is not null
             and now() - live.measured_at <= interval '90 minutes' then 'ok'
        else 'stale'
      end
    )
  )
  from prod, sns, live;
$function$;

revoke all on function public.get_channel_counts() from public;
grant execute on function public.get_channel_counts() to anon, authenticated;
