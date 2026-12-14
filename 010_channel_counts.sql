-- 📦 제휴 상품 수 · SNS 누적 게시 수 — 관제실 트래픽 탭 보조 카드
-- 대표 요청(2026-12-14): "인포크·쿠팡·알리 카드에 등록 상품 수를 표시" + "SNS(인스타·스레드·유튜브 커뮤니티) 게시 건수도 함께"
-- 구조
--   · 30분 트래픽 수집(traffic_snapshots)과 완전히 분리된 경량 표. 스냅샷 payload를 건드리지 않는다.
--   · 하루 1회 20:45 스크립트(scripts/sync_partner_counts.py)가 인포크 페이지의 제휴 링크를 세어 upsert.
--   · SNS 게시 수는 플랫폼 로그인이 필요해 같은 표에 수동/배치 인자로 갱신한다(한 번의 쓰기로 제휴·SNS를 함께).

create table if not exists public.channel_counts (
  platform text primary key
    check (platform in ('coupang', 'aliexpress', 'instagram', 'threads', 'youtube_community')),
  metric text not null default 'products'
    check (metric in ('products', 'posts')),
  label text not null default '',
  count integer not null default 0 check (count >= 0),
  source text not null default '',
  detail jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  created_at timestamptz not null default now()
);

comment on table public.channel_counts is
  '제휴 등록 상품 수(쿠팡·알리)와 SNS 누적 게시 수(인스타·스레드·유튜브 커뮤니티). 트래픽 탭 카드의 보조 숫자.';

alter table public.channel_counts enable row level security;

drop policy if exists channel_counts_representative_read on public.channel_counts;
create policy channel_counts_representative_read on public.channel_counts
  for select to authenticated using (public.is_representative());

revoke all on public.channel_counts from anon, authenticated;
grant select on public.channel_counts to authenticated;
grant select, insert, update, delete on public.channel_counts to service_role;

-- ---------- 쓰기: 푸시 토큰(sha256)으로 제휴·SNS 수치를 한 번에 올린다 ----------
create or replace function public.push_channel_counts(p_token_hash text, p_counts jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_expected text;
  v_key text;
  v_val jsonb;
  v_count integer;
  v_out jsonb := '{}'::jsonb;
begin
  select s.iot_push_token_sha256 into v_expected
  from app_private.settings as s
  where s.singleton = true;

  if v_expected is null or v_expected = '' then
    raise exception '제휴 수치 푸시가 아직 설정되지 않았습니다' using errcode = '42501';
  end if;

  if p_token_hash is null or p_token_hash <> v_expected then
    raise exception '푸시 토큰이 올바르지 않습니다' using errcode = '42501';
  end if;

  if p_counts is null or jsonb_typeof(p_counts) <> 'object' then
    raise exception 'counts는 JSON 객체여야 합니다' using errcode = '22023';
  end if;

  for v_key, v_val in select k, v from jsonb_each(p_counts) loop
    if v_key not in ('coupang', 'aliexpress', 'instagram', 'threads', 'youtube_community') then
      raise exception '알 수 없는 항목입니다: %', v_key using errcode = '22023';
    end if;

    v_count := case
      when jsonb_typeof(v_val) = 'number' then (v_val #>> '{}')::int
      when jsonb_typeof(v_val) = 'object' then coalesce((v_val->>'count')::int, 0)
      else null end;

    if v_count is null or v_count < 0 then
      raise exception '% 값이 올바르지 않습니다', v_key using errcode = '22023';
    end if;

    insert into public.channel_counts as c (platform, metric, label, count, source, detail, updated_at)
    values (
      v_key,
      case when v_key in ('coupang', 'aliexpress') then 'products' else 'posts' end,
      case v_key
        when 'coupang' then '쿠팡 파트너스'
        when 'aliexpress' then '알리 제휴'
        when 'instagram' then '인스타그램'
        when 'threads' then '스레드'
        else '유튜브 커뮤니티' end,
      v_count,
      left(coalesce(case when jsonb_typeof(v_val) = 'object' then v_val->>'source' end, ''), 120),
      case when jsonb_typeof(v_val) = 'object' then coalesce(v_val->'detail', '{}'::jsonb) else '{}'::jsonb end,
      now()
    )
    on conflict (platform) do update
      set count = excluded.count,
          metric = excluded.metric,
          label = excluded.label,
          source = case when excluded.source = '' then c.source else excluded.source end,
          detail = case when excluded.detail = '{}'::jsonb then c.detail else excluded.detail end,
          updated_at = now();

    v_out := v_out || jsonb_build_object(v_key, v_count);
  end loop;

  return v_out;
end;
$$;

comment on function public.push_channel_counts(text, jsonb) is
  '푸시 토큰으로 제휴 등록 상품 수·SNS 게시 수를 upsert 한다(20:45 일일 배치·수동 갱신 공용).';

revoke all on function public.push_channel_counts(text, jsonb) from public;
grant execute on function public.push_channel_counts(text, jsonb) to anon, authenticated;

-- ---------- 읽기: 화면이 한 번에 읽는 모양 ----------
create or replace function public.get_channel_counts()
returns jsonb
language sql
security definer
set search_path = ''
stable
as $$
  select jsonb_build_object(
    'products', jsonb_build_object(
      'coupang', coalesce(sum(count) filter (where platform = 'coupang'), 0),
      'aliexpress', coalesce(sum(count) filter (where platform = 'aliexpress'), 0),
      'inpock', coalesce(sum(count) filter (where platform in ('coupang', 'aliexpress')), 0),
      'updated_at', max(updated_at) filter (where platform in ('coupang', 'aliexpress'))
    ),
    'sns', jsonb_build_object(
      'instagram', coalesce(sum(count) filter (where platform = 'instagram'), 0),
      'threads', coalesce(sum(count) filter (where platform = 'threads'), 0),
      'youtube_community', coalesce(sum(count) filter (where platform = 'youtube_community'), 0),
      'total', coalesce(sum(count) filter (where platform in ('instagram', 'threads', 'youtube_community')), 0),
      'updated_at', max(updated_at) filter (where platform in ('instagram', 'threads', 'youtube_community'))
    )
  )
  from public.channel_counts;
$$;

comment on function public.get_channel_counts() is
  '제휴 등록 상품 수(인포크 합계 포함)와 SNS 누적 게시 수를 한 번에 돌려준다.';

revoke all on function public.get_channel_counts() from public;
grant execute on function public.get_channel_counts() to anon, authenticated;

-- ---------- 최초 값(2026-12-14 실측 — 스크립트가 돌면 덮어쓴다) ----------
insert into public.channel_counts (platform, metric, label, count, source, detail) values
  ('coupang', 'products', '쿠팡 파트너스', 19,
   '2026-12-14 link.inpock.co.kr/life.market 실측(스크립트 이전 값)',
   '{"measured_by": "manual", "note": "계절 음식·용품 그리드 7개 포함"}'::jsonb),
  ('aliexpress', 'products', '알리 제휴', 6,
   '2026-12-14 link.inpock.co.kr/life.market 실측(스크립트 이전 값)',
   '{"measured_by": "manual"}'::jsonb),
  ('instagram', 'posts', '인스타그램', 2,
   '2026-12-14 @comma.seat 프로필 확인',
   '{"account": "comma.seat"}'::jsonb),
  ('threads', 'posts', '스레드', 2,
   '2026-12-14 @comma.seat 프로필 확인',
   '{"account": "comma.seat"}'::jsonb),
  ('youtube_community', 'posts', '유튜브 커뮤니티', 11,
   '2026-12-14 5채널 커뮤니티 탭 확인',
   '{"쉼표의자리": 1, "등대지기": 3, "벡터 라이더 랩": 7, "가끔,상추": 0, "눈깜빡": 0}'::jsonb)
on conflict (platform) do nothing;

-- Realtime: 값이 바뀌면 화면이 바로 갱신
do $$
begin
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public'
      and tablename = 'channel_counts'
  ) then
    alter publication supabase_realtime add table public.channel_counts;
  end if;
end;
$$;
