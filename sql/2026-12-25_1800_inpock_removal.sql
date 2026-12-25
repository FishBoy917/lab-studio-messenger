-- ============================================================================
-- 🧹 인포크(inpock) 파이프라인 제거 · 자체 허브 단일화 — DB 정리 (2026-12-25 IP)
--   대표님 결정(2026-12-25 17:49 KST): "종합몰 개념이였는데.. 버리자.."
--   → 인포크(life.market) 폐기 · 자체 허브(hub.html) 단일화.
--   이 파일이 하는 일(모두 멱등 — 두 번 실행해도 같다):
--     1) pipeline_tracking 의 stage='inpock' 행 삭제 + CHECK 제약에서 'inpock' 제거(7단계 → 6단계)
--     2) schedule_plan 의 partner-2045(인포크 상품 수 동기화 슬롯) 비활성(enabled=false)
--     3) get_channel_counts() 의 등록 상품 수를 commerce_products(자체 허브) 활성 상품 기준 자동 집계로 전환
--        (products.inpock 키 제거 · products.coupang / products.aliexpress / updated_at 만)
--     4) 미사용 commerce_products.inpock_compatible 컬럼 삭제
--   적용: Supabase SQL 1회 실행(카드 밖 운영 1회 — 멱등).
--   되돌리기:
--     1) 제약: alter table public.pipeline_tracking drop constraint if exists pipeline_tracking_stage_check;
--              alter table public.pipeline_tracking add constraint pipeline_tracking_stage_check
--                check (stage in ('affiliate_link','youtube_upload','schedule_publish','pinned_comment','hub_register','inpock','sns'));
--     2) update public.schedule_plan set enabled = true where slot_key = 'partner-2045';
--     3) get_channel_counts() 원래 정의는 010_channel_counts.sql 그대로 재실행(products.inpock 포함 · channel_counts 기준)
--     4) alter table public.commerce_products add column if not exists inpock_compatible boolean not null default true; (값은 복원 안 됨)
--   실행 뒤 확인(읽기):
--     select stage, count(*) from public.pipeline_tracking group by stage order by stage;   -- 'inpock' 행 0
--     select slot_key, enabled from public.schedule_plan where slot_key = 'partner-2045';   -- false
--     select public.get_channel_counts();                                                   -- products: coupang/aliexpress/updated_at (inpock 없음)
--     select count(*) filter (where affiliate_platform = 'coupang') as coupang,
--            count(*) filter (where affiliate_platform = 'aliexpress') as aliexpress
--       from public.commerce_products where active;                                        -- 허브 활성 상품 수(집계와 같은 값)
-- ============================================================================

-- 1) pipeline_tracking — 인포크 단계 기록 삭제 + CHECK 제약 6단계로
delete from public.pipeline_tracking where stage = 'inpock';

alter table public.pipeline_tracking drop constraint if exists pipeline_tracking_stage_check;
alter table public.pipeline_tracking
  add constraint pipeline_tracking_stage_check
  check (stage in ('affiliate_link','youtube_upload','schedule_publish','pinned_comment','hub_register','sns'));

-- 2) partner-2045 일일 슬롯 비활성 (인포크 페이지 스크랩 폐기 — handle_partner 는 무변경 스킵)
update public.schedule_plan set enabled = false, updated_at = now() where slot_key = 'partner-2045';

-- 3) get_channel_counts() — 등록 상품 수를 자체 허브(commerce_products 활성) 기준으로 자동 집계
create or replace function public.get_channel_counts()
returns jsonb
language sql
security definer
set search_path = ''
stable
as $$
  with prod as (
    select
      count(*) filter (where active and affiliate_platform = 'coupang') as coupang,
      count(*) filter (where active and affiliate_platform = 'aliexpress') as aliexpress,
      max(updated_at) filter (where active) as updated_at
    from public.commerce_products
  ),
  sns as (
    select
      coalesce(sum(count) filter (where platform = 'instagram'), 0) as instagram,
      coalesce(sum(count) filter (where platform = 'threads'), 0) as threads,
      coalesce(sum(count) filter (where platform = 'youtube_community'), 0) as youtube_community,
      coalesce(sum(count) filter (where platform in ('instagram', 'threads', 'youtube_community')), 0) as total,
      max(updated_at) filter (where platform in ('instagram', 'threads', 'youtube_community')) as updated_at
    from public.channel_counts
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
      'youtube_community', sns.youtube_community,
      'total', sns.total,
      'updated_at', sns.updated_at
    )
  )
  from prod, sns;
$$;

comment on function public.get_channel_counts() is
  '자체 허브(commerce_products 활성 상품)의 쿠팡·알리 등록 상품 수와 SNS 누적 게시 수를 한 번에 돌려준다. (2026-12-25 IP — 인포크 합계 inpock 키 제거)';

revoke all on function public.get_channel_counts() from public;
grant execute on function public.get_channel_counts() to anon, authenticated;

-- 4) 미사용 컬럼 삭제 — 코드가 읽는 곳 0 (허브 상세 RPC get_commerce_products 도 이 컬럼을 내보내지 않는다)
alter table public.commerce_products drop column if exists inpock_compatible;
