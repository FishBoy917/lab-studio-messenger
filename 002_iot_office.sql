-- Lab Studio 사내 메신저 2단계 1차 — 🏠 IoT 현황 탭 + 🏢 사무실 현황
-- 2026-12-13. 별도 Supabase 프로젝트(lab-messenger)에만 적용. Rider Log·VM 8787과 무관.
--
-- 구성
--   1) public.iot_snapshots  — 최신 상태 1행(singleton). 생활모드·재실·온습도·멀티탭 6개·오프라인 판정
--   2) RLS                   — 로그인한 대표만 SELECT. 브라우저(anon/authenticated)는 쓰기 불가
--   3) push_iot_snapshot()   — VM이 상태를 밀어 넣는 유일한 통로. 토큰은 sha256 해시로만 보관
--   4) get_office()          — 직원 5명 자리 상태·최근 한마디(대표 화면용)
--   5) Realtime 등록          — iot_snapshots 변경을 화면이 새로고침 없이 받는다

-- 0) 푸시 토큰 자리 (값이 아니라 sha256 해시만 들어간다)
alter table app_private.settings
  add column if not exists iot_push_token_sha256 text;

-- 1) 최신 상태 1행 (3D 시각화 및 직관적 색상 구분 반영)
create table if not exists public.iot_snapshots (
  singleton boolean primary key default true check (singleton),
  captured_at timestamptz not null default now(),
  life_mode text not null default 'unknown',
  presence text not null default 'unknown',
  payload jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

comment on table public.iot_snapshots is
  '집안 IoT 최신 상태 1행. VM의 iot_snapshot_push.py가 push_iot_snapshot()으로 갱신한다.';

-- 2) RLS — 대표만 읽기
alter table public.iot_snapshots enable row level security;

drop policy if exists iot_snapshots_representative_read on public.iot_snapshots;
create policy iot_snapshots_representative_read on public.iot_snapshots
  for select to authenticated using (public.is_representative());

revoke all on public.iot_snapshots from anon, authenticated;
grant select on public.iot_snapshots to authenticated;
grant select, insert, update, delete on public.iot_snapshots to service_role;

-- 3) VM 푸시 RPC — 토큰 해시가 맞을 때만 1행 upsert
create or replace function public.push_iot_snapshot(p_token_hash text, p_payload jsonb)
returns timestamptz
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_now timestamptz := now();
  v_expected text;
begin
  select s.iot_push_token_sha256 into v_expected
  from app_private.settings as s
  where s.singleton = true;

  if v_expected is null or v_expected = '' then
    raise exception 'IoT 푸시가 아직 설정되지 않았습니다' using errcode = '42501';
  end if;

  if p_token_hash is null or p_token_hash <> v_expected then
    raise exception '푸시 토큰이 올바르지 않습니다' using errcode = '42501';
  end if;

  if p_payload is null or jsonb_typeof(p_payload) <> 'object' then
    raise exception 'payload는 JSON 객체여야 합니다' using errcode = '22023';
  end if;

  insert into public.iot_snapshots (singleton, captured_at, life_mode, presence, payload, updated_at)
  values (
    true,
    coalesce(nullif(p_payload->>'captured_at', '')::timestamptz, v_now),
    left(coalesce(nullif(p_payload->>'life_mode', ''), 'unknown'), 40),
    left(coalesce(nullif(p_payload->>'presence', ''), 'unknown'), 40),
    p_payload,
    v_now
  )
  on conflict (singleton) do update
    set captured_at = excluded.captured_at,
        life_mode  = excluded.life_mode,
        presence   = excluded.presence,
        payload    = excluded.payload,
        updated_at = v_now;

  return v_now;
end;
$$;

revoke all on function public.push_iot_snapshot(text, jsonb) from public;
grant execute on function public.push_iot_snapshot(text, jsonb) to anon, authenticated;

-- 4) 대표 화면용 직원 자리 현황 (최근 한마디 포함)
create or replace function public.get_office()
returns table (
  agent_key text,
  display_name text,
  last_body text,
  last_at timestamptz,
  last_task_title text,
  today_count integer
)
language plpgsql
stable
security definer
set search_path = ''
as $$
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;

  return query
    select
      a.agent_key,
      a.display_name,
      last_msg.body,
      last_msg.created_at,
      last_task.title,
      (
        select count(*)::integer
        from public.messages as m
        where m.sender_type = 'agent'
          and m.sender_id = a.id
          and m.created_at >= date_trunc('day', now() at time zone 'Asia/Seoul') at time zone 'Asia/Seoul'
      )
    from public.agents as a
    left join lateral (
      select m.body, m.created_at, m.task_id
      from public.messages as m
      where m.sender_type = 'agent' and m.sender_id = a.id
      order by m.created_at desc
      limit 1
    ) as last_msg on true
    left join public.tasks as last_task on last_task.id = last_msg.task_id
    where a.enabled
    order by case a.agent_key
      when 'ruda' then 1 when 'rogi' then 2 when 'moa' then 3
      when 'tori' then 4 when 'grok' then 5 else 9 end;
end;
$$;

revoke all on function public.get_office() from public, anon;
grant execute on function public.get_office() to authenticated;

-- 5) Realtime 등록
do $$
begin
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime'
      and schemaname = 'public'
      and tablename = 'iot_snapshots'
  ) then
    alter publication supabase_realtime add table public.iot_snapshots;
  end if;
end;
$$;
