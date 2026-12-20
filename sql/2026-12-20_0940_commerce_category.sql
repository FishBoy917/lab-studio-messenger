-- 📊 commerce_products.category 컬럼 추가 — 소싱 카테고리 관리 (2026-12-20)
-- 대표님 지시: 채널별 허용 카테고리 목록은 worker/mw_channel_config.py 에서 단일 관리

alter table public.commerce_products add column if not exists category text;
comment on column public.commerce_products.category is '소싱 카테고리(허용 목록은 worker/mw_channel_config.py SOURCING_CATEGORIES 에서 관리).';
create index if not exists commerce_products_category_idx on public.commerce_products (channel, category);

-- get_commerce_products RPC 업데이트 — 반환 JSON에 category 추가
create or replace function public.get_commerce_products(p_channel text)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_result jsonb;
begin
  select jsonb_agg(jsonb_build_object(
    'id', p.id::text,
    'slug', p.slug,
    'title', p.title,
    'subtitle', p.subtitle,
    'price', p.price,
    'original_price', p.original_price,
    'shipping_fee', p.shipping_fee,
    'shipping_days', p.shipping_days,
    'origin', p.origin,
    'images', p.images,
    'specs', p.specs,
    'selling_points', p.selling_points,
    'cautions', p.cautions,
    'affiliate_url', p.affiliate_url,
    'affiliate_platform', p.affiliate_platform,
    'detail_status', p.detail_status,
    'active', p.active,
    'sort_order', p.sort_order,
    'source', p.source,
    'badge', p.badge,
    'cost', p.cost,
    'category', p.category,
    'sourcing_evidence', p.sourcing_evidence
  )) into v_result
  from public.commerce_products as p
  where p.channel = p_channel and p.active = true
  order by p.sort_order, p.title;

  return coalesce(v_result, '[]'::jsonb);
end;
$$;
