-- Lab Studio 사내 메신저 1단계 스키마
-- 별도 Supabase 프로젝트(lab-messenger)에 적용. 기존 Rider Log 프로젝트와 무관.
-- 대표 계정 UUID는 app_private.settings 에 보관하고, 화면에는 anon key 만 둔다.

create schema if not exists app_private;
revoke all on schema app_private from public, anon, authenticated;

create table if not exists app_private.settings (
  singleton boolean primary key default true check (singleton),
  representative_user_id uuid not null
);

revoke all on app_private.settings from public, anon, authenticated;

create or replace function public.is_representative()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    auth.uid() = (
      select s.representative_user_id
      from app_private.settings as s
      where s.singleton = true
    ),
    false
  );
$$;

revoke all on function public.is_representative() from public, anon;
grant execute on function public.is_representative() to authenticated;

-- 1) 지시
create table if not exists public.tasks (
  id uuid primary key default gen_random_uuid(),
  title text not null check (length(title) between 1 and 200),
  description text not null default '',
  status text not null default 'pending'
    check (status in ('pending', 'in_progress', 'completed', 'on_hold', 'rejected')),
  assignee text not null default '',
  created_by uuid not null references auth.users(id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 2) 대화 메시지
create table if not exists public.messages (
  id uuid primary key default gen_random_uuid(),
  task_id uuid references public.tasks(id) on delete set null,
  sender_type text not null check (sender_type in ('representative', 'agent', 'system')),
  sender_id uuid,
  body text not null check (length(body) between 1 and 10000),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 3) 승인·상태 이력 (클라이언트 수정/삭제 없음)
create table if not exists public.task_events (
  id uuid primary key default gen_random_uuid(),
  task_id uuid not null references public.tasks(id) on delete cascade,
  event_type text not null
    check (event_type in ('created', 'approved', 'held', 'rejected', 'status_changed')),
  from_status text
    check (from_status is null or from_status in
      ('pending', 'in_progress', 'completed', 'on_hold', 'rejected')),
  to_status text not null
    check (to_status in ('pending', 'in_progress', 'completed', 'on_hold', 'rejected')),
  actor_type text not null check (actor_type in ('representative', 'agent', 'system')),
  actor_id uuid,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

-- 4) 에이전트 식별 정보만 저장 (토큰·비밀키 없음)
create table if not exists public.agents (
  id uuid primary key default gen_random_uuid(),
  agent_key text not null unique,
  display_name text not null,
  enabled boolean not null default true,
  last_seen_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 5) 웹훅 전달 상태
create table if not exists public.deliveries (
  id uuid primary key default gen_random_uuid(),
  task_id uuid not null references public.tasks(id) on delete cascade,
  agent_id uuid references public.agents(id) on delete set null,
  status text not null default 'pending'
    check (status in ('pending', 'succeeded', 'failed', 'retrying')),
  idempotency_key text not null unique,
  payload jsonb not null default '{}'::jsonb,
  attempt_count integer not null default 0 check (attempt_count >= 0),
  next_attempt_at timestamptz,
  last_http_status integer,
  last_error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 6) 인덱스
create index if not exists tasks_status_updated_idx on public.tasks (status, updated_at desc);
create index if not exists messages_task_created_idx on public.messages (task_id, created_at desc);
create index if not exists messages_created_idx2 on public.messages (created_at desc);
create index if not exists task_events_task_created_idx on public.task_events (task_id, created_at desc);
create index if not exists deliveries_status_next_attempt_idx on public.deliveries (status, next_attempt_at);
create index if not exists deliveries_task_created_idx on public.deliveries (task_id, created_at desc);

-- 7) updated_at 자동 갱신
create or replace function public.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists messages_set_updated_at on public.messages;
create trigger messages_set_updated_at
before update on public.messages
for each row execute function public.set_updated_at();

drop trigger if exists tasks_set_updated_at on public.tasks;
create trigger tasks_set_updated_at
before update on public.tasks
for each row execute function public.set_updated_at();

drop trigger if exists agents_set_updated_at on public.agents;
create trigger agents_set_updated_at
before update on public.agents
for each row execute function public.set_updated_at();

drop trigger if exists deliveries_set_updated_at on public.deliveries;
create trigger deliveries_set_updated_at
before update on public.deliveries
for each row execute function public.set_updated_at();

-- 8) 대표 RPC: 지시 생성 + 최초 메시지 + 이력
create or replace function public.create_task(p_title text, p_description text, p_assignee text default '')
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_task_id uuid := gen_random_uuid();
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;

  if p_title is null or length(btrim(p_title)) not between 1 and 200 then
    raise exception '제목은 1~200자여야 합니다' using errcode = '22023';
  end if;

  if p_description is not null and length(p_description) > 10000 then
    raise exception '내용은 10000자를 넘을 수 없습니다' using errcode = '22023';
  end if;

  insert into public.tasks (id, title, description, status, assignee, created_by)
  values (v_task_id, btrim(p_title), coalesce(p_description, ''), 'pending',
          coalesce(p_assignee, ''), auth.uid());

  insert into public.task_events
    (task_id, event_type, from_status, to_status, actor_type, actor_id)
  values
    (v_task_id, 'created', null, 'pending', 'representative', auth.uid());

  insert into public.messages (task_id, sender_type, sender_id, body)
  values (
    v_task_id,
    'representative',
    auth.uid(),
    concat_ws(E'\n', btrim(p_title), nullif(btrim(coalesce(p_description, '')), ''))
  );

  return v_task_id;
end;
$$;

-- 9) 대표 RPC: 상태 변경 + 이력
create or replace function public.set_task_status(p_task_id uuid, p_status text)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_old_status text;
  v_event_type text;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;

  if p_status is null or p_status not in
    ('pending', 'in_progress', 'completed', 'on_hold', 'rejected') then
    raise exception '허용되지 않은 상태입니다' using errcode = '22023';
  end if;

  select t.status into v_old_status
  from public.tasks as t
  where t.id = p_task_id
  for update;

  if not found then
    raise exception '지시를 찾을 수 없습니다' using errcode = 'P0002';
  end if;

  if v_old_status = p_status then
    return p_status;
  end if;

  update public.tasks set status = p_status where id = p_task_id;

  v_event_type := case p_status
    when 'in_progress' then 'approved'
    when 'on_hold' then 'held'
    when 'rejected' then 'rejected'
    else 'status_changed'
  end;

  insert into public.task_events
    (task_id, event_type, from_status, to_status, actor_type, actor_id)
  values
    (p_task_id, v_event_type, v_old_status, p_status, 'representative', auth.uid());

  return p_status;
end;
$$;

-- 10) 대표 RPC: 메시지 보내기 (특정 지시 대화 또는 전체 채널)
create or replace function public.send_message(p_task_id uuid, p_body text)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_id uuid := gen_random_uuid();
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;

  if p_body is null or length(btrim(p_body)) not between 1 and 10000 then
    raise exception '메시지는 1~10000자여야 합니다' using errcode = '22023';
  end if;

  insert into public.messages (id, task_id, sender_type, sender_id, body)
  values (v_id, p_task_id, 'representative', auth.uid(), btrim(p_body));

  return v_id;
end;
$$;

-- 11) 대표 화면용 피드 (보낸 사람 표시 이름 포함)
create or replace function public.get_feed(p_task_id uuid default null, p_limit integer default 200)
returns table (
  id uuid,
  task_id uuid,
  sender_type text,
  sender_name text,
  body text,
  created_at timestamptz
)
language sql
stable
security invoker
set search_path = ''
as $$
  select sub.id, sub.task_id, sub.sender_type, sub.sender_name, sub.body, sub.created_at
  from (
    select
      m.id,
      m.task_id,
      m.sender_type,
      case
        when m.sender_type = 'representative' then '대표님'
        when m.sender_type = 'system' then '시스템'
        else coalesce(a.display_name, '에이전트')
      end as sender_name,
      m.body,
      m.created_at
    from public.messages as m
    left join public.agents as a
      on m.sender_type = 'agent' and a.id = m.sender_id
    where (p_task_id is null and m.task_id is null) or m.task_id = p_task_id
    order by m.created_at desc, m.id desc
    limit least(coalesce(p_limit, 200), 500)
  ) as sub
  order by sub.created_at asc, sub.id asc;
$$;

revoke all on function public.create_task(text, text, text) from public, anon;
revoke all on function public.set_task_status(uuid, text) from public, anon;
revoke all on function public.send_message(uuid, text) from public, anon;
revoke all on function public.get_feed(uuid, integer) from public, anon;
grant execute on function public.create_task(text, text, text) to authenticated;
grant execute on function public.set_task_status(uuid, text) to authenticated;
grant execute on function public.send_message(uuid, text) to authenticated;
grant execute on function public.get_feed(uuid, integer) to authenticated;

-- 12) RLS: 대표 계정만 읽기
alter table public.messages enable row level security;
alter table public.tasks enable row level security;
alter table public.task_events enable row level security;
alter table public.agents enable row level security;
alter table public.deliveries enable row level security;

drop policy if exists messages_representative_read on public.messages;
create policy messages_representative_read on public.messages
  for select to authenticated using (public.is_representative());

drop policy if exists tasks_representative_read on public.tasks;
create policy tasks_representative_read on public.tasks
  for select to authenticated using (public.is_representative());

drop policy if exists task_events_representative_read on public.task_events;
create policy task_events_representative_read on public.task_events
  for select to authenticated using (public.is_representative());

drop policy if exists agents_representative_read on public.agents;
create policy agents_representative_read on public.agents
  for select to authenticated using (public.is_representative());

drop policy if exists deliveries_representative_read on public.deliveries;
create policy deliveries_representative_read on public.deliveries
  for select to authenticated using (public.is_representative());

revoke all on public.messages, public.tasks, public.task_events, public.agents, public.deliveries
  from anon, authenticated;
grant select on public.messages, public.tasks, public.task_events, public.agents, public.deliveries
  to authenticated;
grant select, insert, update, delete
  on public.messages, public.tasks, public.task_events, public.agents, public.deliveries
  to service_role;

-- 13) Realtime 구독 대상 (대표 화면)
do $$
declare
  t text;
begin
  foreach t in array array['messages', 'tasks', 'task_events', 'deliveries']
  loop
    if not exists (
      select 1 from pg_publication_tables
      where pubname = 'supabase_realtime'
        and schemaname = 'public'
        and tablename = t
    ) then
      execute format('alter publication supabase_realtime add table public.%I', t);
    end if;
  end loop;
end;
$$;

-- 14) AI 직원 목록 (식별 정보만)
insert into public.agents (agent_key, display_name) values
  ('ruda',   '루다'),
  ('rogi',   '로기'),
  ('moa',    '모아'),
  ('tori',   '토리'),
  ('grok',   '그록')
on conflict (agent_key) do nothing;
