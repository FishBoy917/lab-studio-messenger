-- 📊 commerce_products.category 컬럼 추가 — 소싱 카테고리 관리 (2026-12-20)
-- 대표님 지시: 채널별 허용 카테고리 목록은 worker/mw_channel_config.py 에서 단일 관리

alter table public.commerce_products add column if not exists category text;
comment on column public.commerce_products.category is '소싱 카테고리(허용 목록은 worker/mw_channel_config.py SOURCING_CATEGORIES 에서 관리).';
create index if not exists commerce_products_category_idx on public.commerce_products (channel, category);

-- get_commerce_products RPC 업데이트 — 반환 JSON에 category 추가
create or replace function public.get_commerce_products(p_channel text default null)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $function$
  select jsonb_build_object(
    'ok', true,
    'updated_at', max(updated_at),
    'products', coalesce(jsonb_agg(jsonb_build_object(
        'slug', slug, 'channel', channel, 'emoji', emoji, 'title', title, 'subtitle', subtitle,
        'price', price, 'original_price', original_price, 'shipping_fee', shipping_fee, 'shipping_days', shipping_days,
        'images', images, 'specs', specs, 'selling_points', selling_points, 'cautions', cautions,
        'origin', origin, 'affiliate_url', affiliate_url, 'affiliate_platform', affiliate_platform,
        'detail_status', detail_status, 'sort_order', sort_order, 'badge', badge, 'category', category, 'updated_at', updated_at
      ) order by sort_order, slug), '[]'::jsonb)
  )
  from public.commerce_products
  where active and (p_channel is null or p_channel = '' or channel = p_channel);
$function$;
