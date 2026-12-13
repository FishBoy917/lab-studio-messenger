-- 📊 채널 트래픽 탭 — 4채널·제휴 실적 스냅샷
-- 대표 요청(2026-12-13): "채널별 실시간 트래픽 화면 … 꼭 내가 지시 할 필요 없이 볼 수 있도록"
-- 구조: 하루 여러 번 쌓는 이력 행(captured_at). 화면은 최신 1행을 보여 주고,
--       이후 '📊 트래픽 보고서 준비' 등에서 push_traffic_snapshot() 으로 갱신한다.

create table if not exists public.traffic_snapshots (
  id uuid primary key default gen_random_uuid(),
  captured_at timestamptz not null default now(),
  day_kst date not null default ((now() at time zone 'Asia/Seoul')::date),
  source text not null default 'manual',
  note text not null default '',
  payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

comment on table public.traffic_snapshots is
  '유튜브 4채널 조회수·구독, 인포크·쿠팡·알리 제휴 실적 스냅샷. 최신 행을 화면에 표시한다.';

create index if not exists traffic_snapshots_captured_idx
  on public.traffic_snapshots (captured_at desc);

alter table public.traffic_snapshots enable row level security;

drop policy if exists traffic_snapshots_representative_read on public.traffic_snapshots;
create policy traffic_snapshots_representative_read on public.traffic_snapshots
  for select to authenticated using (public.is_representative());

revoke all on public.traffic_snapshots from anon, authenticated;
grant select on public.traffic_snapshots to authenticated;
grant select, insert, update, delete on public.traffic_snapshots to service_role;

-- VM·로기·모아가 같은 푸시 토큰(sha256)으로 새 행을 넣는 통로
create or replace function public.push_traffic_snapshot(p_token_hash text, p_payload jsonb)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_expected text;
  v_id uuid := gen_random_uuid();
begin
  select s.iot_push_token_sha256 into v_expected
  from app_private.settings as s
  where s.singleton = true;

  if v_expected is null or v_expected = '' then
    raise exception '트래픽 푸시가 아직 설정되지 않았습니다' using errcode = '42501';
  end if;

  if p_token_hash is null or p_token_hash <> v_expected then
    raise exception '푸시 토큰이 올바르지 않습니다' using errcode = '42501';
  end if;

  if p_payload is null or jsonb_typeof(p_payload) <> 'object' then
    raise exception 'payload는 JSON 객체여야 합니다' using errcode = '22023';
  end if;

  insert into public.traffic_snapshots (id, captured_at, day_kst, source, note, payload)
  values (
    v_id,
    coalesce(nullif(p_payload->>'captured_at', '')::timestamptz, now()),
    coalesce(nullif(p_payload->>'day_kst', '')::date, (now() at time zone 'Asia/Seoul')::date),
    left(coalesce(nullif(p_payload->>'source', ''), 'manual'), 40),
    left(coalesce(nullif(p_payload->>'note', ''), ''), 500),
    p_payload
  );

  return v_id;
end;
$$;

revoke all on function public.push_traffic_snapshot(text, jsonb) from public;
grant execute on function public.push_traffic_snapshot(text, jsonb) to anon, authenticated;

-- Realtime: 새 스냅샷이 들어오면 화면이 바로 갱신
do $$
begin
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public'
      and tablename = 'traffic_snapshots'
  ) then
    alter publication supabase_realtime add table public.traffic_snapshots;
  end if;
end;
$$;
