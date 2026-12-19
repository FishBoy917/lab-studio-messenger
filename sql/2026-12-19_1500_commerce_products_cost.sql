-- 🛒 commerce_products 원가(cost) 칸 추가 — 2026-12-19
alter table public.commerce_products add column if not exists cost integer check (cost is null or cost >= 0);
comment on column public.commerce_products.cost is '상품 원가(도매·1688 구매가, 원). 비어 있으면 제작회의 차단';
