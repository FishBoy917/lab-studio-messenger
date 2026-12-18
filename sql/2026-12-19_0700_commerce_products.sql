-- 🛍️ 채널별 전문몰 자체 허브 상품 카탈로그 — 2026-12-19
-- 대표님 지시 #56800·#56813·#56820: 인포크(종합몰) + 우리 자체 허브(채널별 전문몰·상세페이지)
-- 읽기: hub.html(로그인 없음)이 public.get_commerce_products(p_channel) RPC(security definer)로 조회.
-- 쓰기: Management API(SQL) 시드·관리. anon 은 테이블 직접 접근 불가.

create table if not exists public.commerce_products (
  id uuid primary key default gen_random_uuid(),
  slug text not null unique,
  channel text not null check (channel in ('comma','commafinds','vector','lighthouse','gakkeum','nyunkkambbak')),
  emoji text not null default '',
  title text not null check (length(title) between 1 and 240),
  subtitle text not null default '',
  price integer check (price is null or price >= 0),
  original_price integer check (original_price is null or original_price >= 0),
  shipping_fee integer check (shipping_fee is null or shipping_fee >= 0),
  shipping_days text not null default '',
  images jsonb not null default '[]'::jsonb,
  specs jsonb not null default '{}'::jsonb,
  selling_points jsonb not null default '[]'::jsonb,
  cautions jsonb not null default '[]'::jsonb,
  origin text not null default '',
  affiliate_url text not null,
  affiliate_platform text not null default 'coupang' check (affiliate_platform in ('coupang','aliexpress','other')),
  detail_status text not null default 'basic' check (detail_status in ('full','basic')),
  active boolean not null default true,
  inpock_compatible boolean not null default true,
  sort_order integer not null default 0,
  source text not null default '',
  badge text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

comment on table public.commerce_products is
  '채널별 전문몰(자체 허브) 상품 카탈로그. 인포크는 종합몰로 유지하고, 자체 허브는 채널별 맞춤 상품만 상세페이지로 노출한다.';

create index if not exists commerce_products_channel_idx on public.commerce_products (channel, sort_order);
create index if not exists commerce_products_active_idx on public.commerce_products (active);

alter table public.commerce_products enable row level security;

drop policy if exists commerce_products_representative_read on public.commerce_products;
create policy commerce_products_representative_read on public.commerce_products
  for select to authenticated using (public.is_representative());

drop policy if exists commerce_products_representative_write on public.commerce_products;
create policy commerce_products_representative_write on public.commerce_products
  for all to authenticated using (public.is_representative()) with check (public.is_representative());

revoke all on public.commerce_products from anon, authenticated;
grant select, insert, update on public.commerce_products to authenticated;
grant select, insert, update, delete on public.commerce_products to service_role;

-- ---------- 읽기 RPC (허브 페이지 — 로그인 없이) ----------
create or replace function public.get_commerce_products(p_channel text default null)
returns jsonb
language sql
security definer
set search_path = ''
stable
as $$
  select jsonb_build_object(
    'ok', true,
    'updated_at', max(updated_at),
    'products', coalesce(jsonb_agg(jsonb_build_object(
        'slug', slug, 'channel', channel, 'emoji', emoji, 'title', title, 'subtitle', subtitle,
        'price', price, 'original_price', original_price, 'shipping_fee', shipping_fee, 'shipping_days', shipping_days,
        'images', images, 'specs', specs, 'selling_points', selling_points, 'cautions', cautions,
        'origin', origin, 'affiliate_url', affiliate_url, 'affiliate_platform', affiliate_platform,
        'detail_status', detail_status, 'sort_order', sort_order, 'badge', badge, 'updated_at', updated_at
      ) order by sort_order, slug), '[]'::jsonb)
  )
  from public.commerce_products
  where active and (p_channel is null or p_channel = '' or channel = p_channel);
$$;

comment on function public.get_commerce_products(text) is
  '채널별 전문몰 상품 목록(활성만). p_channel 없으면 전체. 로그인 없는 허브 페이지가 anon 키로 호출한다.';

revoke all on function public.get_commerce_products(text) from public;
grant execute on function public.get_commerce_products(text) to anon, authenticated;

-- ---------- 초기 시드: 인포크 life.market 2026-12-19 실측 32개 + 12/15~12/18 쇼츠 소싱 상세 6개 = 38개 ----------
insert into public.commerce_products (slug, channel, emoji, title, subtitle, price, original_price, shipping_fee, shipping_days, images, specs, selling_points, cautions, origin, affiliate_url, affiliate_platform, detail_status, active, inpock_compatible, sort_order, source, badge)
values
  ('comma-carpet', 'comma', '🧶', '레시앙뜨 크리미 카페트 사각', '겨울 원룸 바닥, 침대 옆 한 칸만 깔아도 차가운 장판 위가 덜 시려요', 23600, 50000, null, '', '["hub-img/comma-carpet-1.jpg"]'::jsonb, '{"상품명": "레시앙뜨 크리미 카페트 사각", "형태": "사각 카페트 1장", "정가": "50,000원 (52% 할인)", "가격 확인": "2026-12-17 쿠팡 파트너스 골드박스 특가"}'::jsonb, '["겨울 원룸 바닥, 침대 옆 한 칸만 깔아도 차가운 장판 위 발 시림을 덜어 줍니다", "정가 50,000원 → 23,600원 (52% 할인) · 26,400원 절약", "맨 장판 위에 한 장 펴서 쓰는 사각 카페트입니다"]'::jsonb, '["물을 쏟으면 바로 닦아야 합니다 (세탁·건조 필요)", "골드박스 특가 기준 가격(2026-12-17 확인) — 구매 전 가격을 확인하세요"]'::jsonb, '', 'https://link.coupang.com/a/jxjvmmHVEi', 'coupang', 'full', true, true, 1, '12-17 RECORD + cs05 소싱 데이터', ''),
  ('comma-gel-cushion', 'comma', '🪑', '듀오백 듀얼젤 방석, 블랙', '의자에 하루 8시간 앉아도 꼬리뼈가 덜 눌리는 가운데 홈 구조의 젤 방석', 20050, 49000, null, '', '["hub-img/comma-gel-cushion-1.jpg"]'::jsonb, '{"상품명": "듀오백 듀얼젤 방석", "색상": "블랙", "구조": "가운데가 꺼진 홈 구조(꼬리뼈 압력 분산)", "정가": "49,000원 (59% 할인)", "가격 확인": "2026-12-17 쿠팡 파트너스 골드박스 특가"}'::jsonb, '["가운데가 꺼진 구조라 앉을 때 꼬리뼈가 덜 눌립니다", "듀얼젤이 가운데를 받쳐 줘 장시간 앉는 의자에 적합합니다", "정가 49,000원 → 20,050원 (59% 할인) · 28,950원 절약"]'::jsonb, '["두꺼워서 낮은 의자에는 안 맞을 수 있습니다", "가격 확인일 2026-12-17 — 구매 전 가격을 확인하세요"]'::jsonb, '', 'https://link.coupang.com/a/jxjwRdpccK', 'coupang', 'full', true, true, 2, '12-17 RECORD + cs05 소싱 데이터', ''),
  ('comma-livingbox', 'comma', '🧺', '코멧 홈 프리미엄 옥스퍼드 리빙박스 100L, 그레이, 2개', '이불 쌓인 옷장 위 정리 — 접어서 넣고 앞창으로 바로 확인', 12370, 25900, null, '', '["hub-img/comma-livingbox-1.jpg"]'::jsonb, '{"상품명": "코멧 홈 프리미엄 옥스퍼드 리빙박스", "용량": "100L × 2개", "색상": "그레이", "소재": "옥스퍼드 원단", "정가": "25,900원 (52% 할인)"}'::jsonb, '["이불·니트를 접어 넣고 앞창(앞지퍼)으로 안을 바로 확인할 수 있습니다", "위로 쌓아도 잘 무너지지 않아 옷장 위 정리에 적합합니다", "2개 12,370원 (정가 25,900원) · 13,530원 절약"]'::jsonb, '["통풍이 되지 않으니 젖은 옷은 넣지 마세요"]'::jsonb, '', 'https://link.coupang.com/a/jvDLJ6olIi', 'coupang', 'full', true, true, 3, '12-16 RECORD + cs04 소싱 데이터', ''),
  ('comma-bathroom-shelf', 'comma', '🚿', '더트롱 고강도 스테인레스 무타공 욕실선반, 2개, 실버', '드릴 없이 타일 벽에 붙이는 욕실 선반 2개', 19800, 40000, null, '', '["hub-img/comma-bathroom-shelf-1.jpg"]'::jsonb, '{"상품명": "더트롱 고강도 스테인레스 무타공 욕실선반", "구성": "2개", "색상": "실버", "재질": "스테인레스", "설치": "무타공(타일 벽에 부착)", "정가": "40,000원 (50% 할인)"}'::jsonb, '["샴푸병을 바닥에 두지 않고 벽에 올려 수납할 수 있습니다", "타일만 닦고 붙이면 끝 — 드릴·타공이 필요 없습니다", "2개 19,800원 (정가 40,000원) · 20,200원 절약"]'::jsonb, '["벽지·페인트 벽에는 붙지 않습니다. 타일 벽에만 쓰세요", "붙이기 전 기름기를 닦아내야 잘 붙습니다"]'::jsonb, '', 'https://link.coupang.com/a/jvDNcZqjHU', 'coupang', 'full', true, true, 4, '12-16 RECORD + cs04 소싱 데이터', ''),
  ('comma-draft-strip', 'comma', '❄️', '에코와이드 끼우는 문풍지 창문 틈새막이, M, 4개', '창문 닫았는데도 발밑이 으스스할 때 — 창틀 홈에 끼우는 외풍 차단', 14600, 40500, null, '', '["hub-img/comma-draft-strip-1.jpg"]'::jsonb, '{"상품명": "에코와이드 끼우는 문풍지 창문 틈새막이", "사이즈": "M", "구성": "4개", "설치": "창틀 홈에 끼우는 방식(접착제 불필요)", "정가": "40,500원 (63% 할인)", "평점": "4.5 · 리뷰 2,008개 (2026-12-15 확인)"}'::jsonb, '["접착제 없이 창틀 홈에 밀어 넣기만 하면 외풍을 막을 수 있습니다", "미닫이창·현관문 틈새에 쓸 수 있습니다", "M 사이즈 4개 14,600원 — 개당 3,650원"]'::jsonb, '["사기 전에 창틀 홈 폭을 재보세요. 홈보다 두꺼우면 창문이 안 닫히고, 얇으면 그냥 빠집니다"]'::jsonb, '', 'https://link.coupang.com/a/jtY3vsKlFY', 'coupang', 'full', true, true, 5, '12-15 RECORD + cs03 소싱 데이터', ''),
  ('comma-compress-pouch', 'comma', '👕', '니드잇 여행용 압축 파우치 4종 세트', '패딩 하나에 캐리어가 안 닫힐 때 — 지퍼만 잠그면 부피가 줄어듭니다', 8900, 21900, null, '로켓배송', '["hub-img/comma-compress-pouch-1.jpg"]'::jsonb, '{"상품명": "니드잇 여행용 압축 파우치", "구성": "4종 세트", "방식": "지퍼형(무전원 — 펌프·청소기 불필요)", "배송": "로켓배송", "정가": "21,900원 (59% 할인)"}'::jsonb, '["지퍼를 잠그면 공기가 빠지면서 부피가 줄어듭니다 (펌프·청소기 불필요)", "겨울 패딩처럼 부피가 큰 옷을 캐리어에 넣을 때 유용합니다", "4종 세트 8,900원 (정가 21,900원)"]'::jsonb, '["구김에 약합니다 — 셔츠보다는 패딩·니트·수건에 쓰세요"]'::jsonb, '', 'https://link.coupang.com/a/jtY95qiEcS', 'coupang', 'full', true, true, 6, '12-15 RECORD + cs03 소싱 데이터', ''),
  ('comma-quilted-curtain', 'comma', '🪟', '코멧 방한 사각 누빔 커튼 (커튼핀 12개 포함)', '창문 외풍 막는 누빔 방한 커튼 — 핀 12개 포함', 13990, 32900, null, '', '["hub-img/comma-quilted-curtain-1.jpg"]'::jsonb, '{"상품명": "코멧 방한 사각 누빔 커튼", "구성": "누빔 커튼 1장 + 커튼핀 12개", "고정 방식": "핀 고정(커튼봉 별도 필요)", "정가": "32,900원 (57% 할인)"}'::jsonb, '["누빔 사각 커튼 한 장으로 창문 외풍을 막습니다", "커튼핀 12개가 포함되어 있어 바로 달 수 있습니다", "13,990원 (정가 32,900원) · 18,910원 절약"]'::jsonb, '["핀으로 다는 방식이라 커튼봉이 따로 필요합니다"]'::jsonb, '', 'https://link.coupang.com/a/jyNS1jE0BM', 'coupang', 'full', true, true, 7, '12-18 package.json + cs06 소싱 데이터', ''),
  ('comma-nonslip-hanger', 'comma', '🧥', '샤바스 논슬립 어깨뿔방지 옷걸이, 블랙, 20개', '니트 어깨가 밀리지 않는 논슬립 옷걸이 20개', 13710, 18290, null, '', '["hub-img/comma-nonslip-hanger-1.jpg"]'::jsonb, '{"상품명": "샤바스 논슬립 어깨뿔방지 옷걸이", "색상": "블랙", "구성": "20개", "정가": "18,290원 (25% 할인)"}'::jsonb, '["논슬립이라 니트가 어깨에서 밀리지 않습니다", "어깨뿔 방지 디자인으로 니트 어깨선이 덜 무너집니다", "20개 13,710원 — 하나당 685원"]'::jsonb, '["색상은 블랙 한 가지만 나옵니다"]'::jsonb, '', 'https://link.coupang.com/a/jyNUmiTa3w', 'coupang', 'full', true, true, 8, '12-18 package.json + cs06 소싱 데이터', ''),
  ('comma-09', 'comma', '', '매직스폰지 정품매직블럭 청소용품 매직폼 매직블럭(특대형50개)', '', null, null, null, '', '["hub-img/p09.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/deJ3lD', 'coupang', 'basic', true, true, 109, '인포크 life.market 2026-12-19 실측', ''),
  ('comma-10', 'comma', '', '토리든 다이브인 저분자 히알루론산 세럼', '', null, null, null, '', '["hub-img/p10.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/deoRwf', 'coupang', 'basic', true, true, 110, '인포크 life.market 2026-12-19 실측', ''),
  ('comma-11', 'comma', '', '마녀공장 퓨어 클렌징 오일', '', null, null, null, '', '["hub-img/p11.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/dem70v', 'coupang', 'basic', true, true, 111, '인포크 life.market 2026-12-19 실측', ''),
  ('comma-12', 'comma', '', '일소 슈퍼 멜팅 세범 소프트너 피지 클리너', '', null, null, null, '', '["hub-img/p12.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/demIw9', 'coupang', 'basic', true, true, 112, '인포크 life.market 2026-12-19 실측', ''),
  ('comma-13', 'comma', '', '개성 김치왕만두', '', null, null, null, '', '["hub-img/p13.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/ddrBxW', 'coupang', 'basic', true, true, 113, '인포크 life.market 2026-12-19 실측', ''),
  ('comma-14', 'comma', '', '한일의료기 전기장판/전기매트', '', null, null, null, '', '["hub-img/p14.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/ddOCR8', 'coupang', 'basic', true, true, 114, '인포크 life.market 2026-12-19 실측', ''),
  ('comma-15', 'comma', '', '바이맘 난방텐트', '', null, null, null, '', '["hub-img/p15.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/ddOzLu', 'coupang', 'basic', true, true, 115, '인포크 life.market 2026-12-19 실측', ''),
  ('comma-16', 'comma', '', '3M 이중구조 보온시트 에어캡', '', null, null, null, '', '["hub-img/p16.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/ddOyoV', 'coupang', 'basic', true, true, 116, '인포크 life.market 2026-12-19 실측', ''),
  ('comma-17', 'comma', '', '발난로 핫팩', '', null, null, null, '', '["hub-img/p17.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/ddroah', 'coupang', 'basic', true, true, 117, '인포크 life.market 2026-12-19 실측', ''),
  ('comma-18', 'comma', '', '위닉스 전기 온풍기', '', null, null, null, '', '["hub-img/p18.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/ddcieb', 'coupang', 'basic', true, true, 118, '인포크 life.market 2026-12-19 실측', ''),
  ('comma-19', 'comma', '', '하루온 군인핫팩', '', null, null, null, '', '["hub-img/p19.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/ddrcVM', 'coupang', 'basic', true, true, 119, '인포크 life.market 2026-12-19 실측', ''),
  ('commafinds-laundry-basket', 'commafinds', '🧺', '접이식 세탁물 분류 바구니 (팝업 메쉬 2칸, 58×36×36cm)', '접으면 납작, 펼치면 두 칸 — 원룸 빨래 분류 바구니', 2260, 4696, null, '', '["hub-img/commafinds-laundry-basket-1.jpg", "hub-img/commafinds-laundry-basket-2.jpg", "hub-img/commafinds-laundry-basket-3.jpg", "hub-img/commafinds-laundry-basket-4.jpg", "hub-img/commafinds-laundry-basket-5.jpg", "hub-img/commafinds-laundry-basket-6.jpg", "hub-img/commafinds-laundry-basket-7.jpg"]'::jsonb, '{"상품명": "접이식 세탁물 분류 바구니", "사이즈": "58 × 36 × 36cm", "구성": "2칸 (팝업 메쉬)", "방식": "접이식 — 접으면 납작", "정가": "4,696원 (51% 할인)"}'::jsonb, '["접으면 납작해져 틈새에 세워 둘 수 있습니다", "펼치면 두 칸이라 속옷과 빨래를 나눠 넣을 수 있습니다", "2,260원 (정가 4,696원) · 2,436원 절약"]'::jsonb, '["큰 이불을 넣기엔 작은 편입니다 — 세탁물이 많으면 큰 사이즈를 권장합니다"]'::jsonb, '', 'https://s.click.aliexpress.com/e/_c4SsaiZ3', 'aliexpress', 'full', true, true, 1, '12-18 package.json + cs06 소싱 데이터', ''),
  ('commafinds-desk-drawer', 'commafinds', '🗄️', '자가 접착식 숨은 책상 서랍 (21.8×15.6×3.2cm)', '책상 밑에 붙이면 서랍이 생깁니다 — 펜·충전기·잡동사니 수납', 1612, 3227, null, '', '["hub-img/commafinds-desk-drawer-1.jpg", "hub-img/commafinds-desk-drawer-2.jpg", "hub-img/commafinds-desk-drawer-3.jpg", "hub-img/commafinds-desk-drawer-4.jpg", "hub-img/commafinds-desk-drawer-5.jpg", "hub-img/commafinds-desk-drawer-6.jpg", "hub-img/commafinds-desk-drawer-7.jpg"]'::jsonb, '{"상품명": "자가 접착식 숨은 책상 서랍", "사이즈": "21.8 × 15.6 × 3.2cm", "설치": "자가 접착식", "사용 전 대기": "붙이고 30초 누른 뒤 24시간 뒤 사용", "정가": "3,227원 (50% 할인)"}'::jsonb, '["책상 밑에 붙이면 서랍이 하나 생깁니다", "펜·충전기·잡동사니가 들어가고 물병도 버틸 만큼 튼튼합니다", "1,612원 (정가 3,227원) · 1,615원 절약"]'::jsonb, '["붙이고 30초 누른 뒤, 사용은 24시간 기다려야 합니다"]'::jsonb, '', 'https://s.click.aliexpress.com/e/_c3YGDxlf', 'aliexpress', 'full', true, true, 2, '12-18 package.json + cs06 소싱 데이터', ''),
  ('commafinds-00', 'commafinds', '🚿', '실리콘 배수구 거름망', '', 1934, null, null, '', '["hub-img/p00.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://s.click.aliexpress.com/e/_c3xjdBvf', 'aliexpress', 'basic', true, true, 100, '인포크 life.market 2026-12-19 실측', ''),
  ('commafinds-01', 'commafinds', '🧺', '접는 채소 씻는 바구니', '', 2860, null, null, '', '["hub-img/p01.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://s.click.aliexpress.com/e/_c3QDu56h', 'aliexpress', 'basic', true, true, 101, '인포크 life.market 2026-12-19 실측', ''),
  ('commafinds-04', 'commafinds', '🛒', '5단 회전 카트', '', 8330, null, null, '', '["hub-img/p04.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://s.click.aliexpress.com/e/_c38qOY8t', 'aliexpress', 'basic', true, true, 104, '인포크 life.market 2026-12-19 실측', ''),
  ('commafinds-05', 'commafinds', '🧊', '밀폐용기 8개 세트', '', 4460, null, null, '', '["hub-img/p05.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://s.click.aliexpress.com/e/_c3JUinX3', 'aliexpress', 'basic', true, true, 105, '인포크 life.market 2026-12-19 실측', ''),
  ('commafinds-08', 'commafinds', '🖱️', '책상 아래 360° 회전 마우스 트레이 (알리 실구매)', '', null, null, null, '', '["hub-img/p08.jpg"]'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://s.click.aliexpress.com/e/_c45b4Bwt', 'aliexpress', 'basic', true, true, 108, '인포크 life.market 2026-12-19 실측', ''),
  ('vector-20', 'vector', '🚨', '현역 라이더 PICK! 안전을 위한 필수템 [배달링]', '🛵 운전 중 스마트폰 조작 금지! 라이더 필수 안전템

손가락에 착용하여 원터치로 배달앱', null, null, null, '', '["hub-img/p20.jpg"]'::jsonb, '{"상품 설명": "🛵 운전 중 스마트폰 조작 금지! 라이더 필수 안전템\n\n손가락에 착용하여 원터치로 배달앱"}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/cZdpc2', 'coupang', 'basic', true, true, 120, '인포크 life.market 2026-12-19 실측', ''),
  ('vector-21', 'vector', '', '오토바이 전용 풀HD 방수 블랙박스 (WiFi & GPS)', 'Kocam 오토바이 블랙박스 Full HD 1080P, 전신 방수, WiFi/GPS', null, null, null, '', '["hub-img/p21.jpg"]'::jsonb, '{"상품 설명": "Kocam 오토바이 블랙박스 Full HD 1080P, 전신 방수, WiFi/GPS"}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://s.click.aliexpress.com/e/_c3GL0pAP', 'aliexpress', 'basic', true, true, 121, '인포크 life.market 2026-12-19 실측', ''),
  ('vector-22', 'vector', '', '오토바이 헬멧 김서림 방지 + 레인프루프 안티포그 필름', '[강력한 김서림 방지] 헬멧 내부와 외부의 온도 차이로 발생하는 입김, 습기, 김서림을 원', null, null, null, '', '["hub-img/p22.jpg"]'::jsonb, '{"상품 설명": "[강력한 김서림 방지] 헬멧 내부와 외부의 온도 차이로 발생하는 입김, 습기, 김서림을 원"}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://s.click.aliexpress.com/e/_c4b8TxOR', 'aliexpress', 'basic', true, true, 122, '인포크 life.market 2026-12-19 실측', ''),
  ('vector-23', 'vector', '🏍️', '주행 중 절대 안 떨어지는 ''미니 카메라 거치''! 초강력 자석 POV 클립 마운트', '👉 지금 바로 알리익스프레스에서 라이딩의 질을 높일 마운트를 만나보세요!', null, null, null, '', '["hub-img/p23.jpg"]'::jsonb, '{"상품 설명": "👉 지금 바로 알리익스프레스에서 라이딩의 질을 높일 마운트를 만나보세요!"}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://s.click.aliexpress.com/e/_c3GcCXAR', 'aliexpress', 'basic', true, true, 123, '인포크 life.market 2026-12-19 실측', ''),
  ('lighthouse-24', 'lighthouse', '👀', '안심하세요! AI 돌봄 캠봇 홈 CCTV (양방향 통화)', '쓰러짐 감지, 양방향 통화, 앱 원격 확인! 부모님 안전을 위한 AI 홈캠입니다.', null, null, null, '', '["hub-img/p24.jpg"]'::jsonb, '{"상품 설명": "쓰러짐 감지, 양방향 통화, 앱 원격 확인! 부모님 안전을 위한 AI 홈캠입니다."}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/cZrxhu', 'coupang', 'basic', true, true, 124, '인포크 life.market 2026-12-19 실측', ''),
  ('lighthouse-25', 'lighthouse', '📺', '눈으로 보는 AI! 구글 네스트 허브 (영상/화상통화)', '"OK Google"로 유튜브, 레시피, 화상통화까지! 시니어의 삶을 스마트하게.', null, null, null, '', '["hub-img/p25.jpg"]'::jsonb, '{"상품 설명": "\"OK Google\"로 유튜브, 레시피, 화상통화까지! 시니어의 삶을 스마트하게."}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/cZrEiT', 'coupang', 'basic', true, true, 125, '인포크 life.market 2026-12-19 실측', ''),
  ('lighthouse-26', 'lighthouse', '👂', '음성으로 끝! AKG AI 스마트 스피커 (가전 제어)', '리모컨/스마트폰 필요 없어요! 음성으로 TV, 에어컨을 제어하는 어르신용 스피커.', null, null, null, '', '["hub-img/p26.jpg"]'::jsonb, '{"상품 설명": "리모컨/스마트폰 필요 없어요! 음성으로 TV, 에어컨을 제어하는 어르신용 스피커."}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/cZrCub', 'coupang', 'basic', true, true, 126, '인포크 life.market 2026-12-19 실측', ''),
  ('gakkeum-27', 'gakkeum', '🌱', '실제로 쓰는 액비 · 네오 솔루션 1 부스터 1L', '질소·인산·칼륨·마그네슘+유기탄소 · 40L당 10cc, 3일마다 · 1,000ml', 18600, 25000, null, '', '["hub-img/p27.jpg"]'::jsonb, '{"상품 설명": "질소·인산·칼륨·마그네슘+유기탄소 · 40L당 10cc, 3일마다 · 1,000ml"}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/jtEvO6s3SS', 'coupang', 'basic', true, true, 127, '인포크 life.market 2026-12-19 실측', ''),
  ('gakkeum-28', 'gakkeum', '💡', 'AI 시대 필수템! 앱으로 키우는 스마트 수경재배 키트', '🌿 물만 부으면 끝! 시니어/초보도 실패 없는 스마트 농장', null, null, null, '', '["hub-img/p28.jpg"]'::jsonb, '{"상품 설명": "🌿 물만 부으면 끝! 시니어/초보도 실패 없는 스마트 농장"}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/cYSAeO', 'coupang', 'basic', true, true, 128, '인포크 life.market 2026-12-19 실측', ''),
  ('gakkeum-29', 'gakkeum', '🌿', '수경재배 꿀수확템', '수경재배/텃밭 수확용 ''엄지칼 손가락칼 골무'' 세트', null, null, null, '', '["hub-img/p29.jpg"]'::jsonb, '{"상품 설명": "수경재배/텃밭 수확용 ''엄지칼 손가락칼 골무'' 세트"}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/cZ20sF', 'coupang', 'basic', true, true, 129, '인포크 life.market 2026-12-19 실측', ''),
  ('gakkeum-30', 'gakkeum', '💧', '진짜 전문가들이 쓰는 영양제! 물푸레 수경재배 양액 (A/B액)', '🌱 잎채소부터 화훼까지! 영양 성분 완벽 밸런스', null, null, null, '', '["hub-img/p30.jpg"]'::jsonb, '{"상품 설명": "🌱 잎채소부터 화훼까지! 영양 성분 완벽 밸런스"}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/cYXpPF', 'coupang', 'basic', true, true, 130, '인포크 life.market 2026-12-19 실측', ''),
  ('gakkeum-31', 'gakkeum', '💧', '[필수템] 전동 물 교체 펌프', '수경재배 시 물 교환 할 때 꼭 필요해요.

스위치 On/Off 하나로 물 교체 끝!', null, null, null, '', '["hub-img/p31.jpg"]'::jsonb, '{"상품 설명": "수경재배 시 물 교환 할 때 꼭 필요해요.\n\n스위치 On/Off 하나로 물 교체 끝!"}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 'https://link.coupang.com/a/cYXAB1', 'coupang', 'basic', true, true, 131, '인포크 life.market 2026-12-19 실측', '')
on conflict (slug) do update set
  channel = excluded.channel, emoji = excluded.emoji, title = excluded.title, subtitle = excluded.subtitle,
  price = excluded.price, original_price = excluded.original_price, shipping_fee = excluded.shipping_fee,
  shipping_days = excluded.shipping_days, images = excluded.images, specs = excluded.specs,
  selling_points = excluded.selling_points, cautions = excluded.cautions, origin = excluded.origin,
  affiliate_url = excluded.affiliate_url, affiliate_platform = excluded.affiliate_platform,
  detail_status = excluded.detail_status, active = excluded.active, inpock_compatible = excluded.inpock_compatible,
  sort_order = excluded.sort_order, source = excluded.source, badge = excluded.badge, updated_at = now();
