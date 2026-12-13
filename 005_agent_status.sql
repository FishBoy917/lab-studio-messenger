-- 👥 직원 상태 점·말풍선 실제 동기화 — agents.status / status_note / status_at
-- 대표님 지적(2026-12-13 10:22): "모두 작업 중인데 오늘 업무는 1건이고 이미 종료되었는데.. 무엇을 하고 있는지"
-- 원인: 화면이 '마지막 메시지 시각'만 보고 점을 정해서, 10:14 E2E 확인 메시지 한 줄에 5명이 모두 '작업 중'이 됐다.
-- 해결: 상태(status)와 한마디(status_note)를 DB에 두고, 화면은 그 값을 그대로 표시한다.
--       'working'은 status_at 기준 30분이 지나면 자동으로 'idle'(대기)로 내려가, 손 떼도 좀비 '작업 중'이 남지 않는다.
--       'always'는 상시 가동 장비(토리 VM) 전용으로, 시간이 지나도 '가동 중'으로 유지된다.

alter table public.agents
  add column if not exists status text not null default 'idle',
  add column if not exists status_note text not null default '',
  add column if not exists status_at timestamptz not null default now();

-- 허용값 제약 (이미 있으면 다시 만들지 않는다)
do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'agents_status_check' and conrelid = 'public.agents'::regclass
  ) then
    alter table public.agents
      add constraint agents_status_check
      check (status in ('idle', 'working', 'always', 'offline'));
  end if;
end;
$$;

comment on column public.agents.status is
  'idle=대기, working=작업 중(30분 지나면 자동 대기), always=상시 가동(VM 장비), offline=오프라인';
comment on column public.agents.status_note is
  '자리 말풍선에 그대로 보이는 한마디. 비어 있으면 마지막 메시지 본문을 쓴다.';

-- get_office 반환 열이 바뀌므로 기존 함수를 지우고 새로 만든다.
drop function if exists public.get_office();

create function public.get_office()
returns table (
  agent_key text,
  display_name text,
  last_body text,
  last_at timestamptz,
  last_task_title text,
  today_count integer,
  status text,
  status_note text,
  status_at timestamptz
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
      ),
      -- 화면이 그대로 쓰는 '지금 상태' (만료 규칙 포함)
      case
        when a.status = 'always' then 'always'
        when a.status = 'working' and a.status_at >= now() - interval '30 minutes' then 'working'
        when a.status = 'offline' then 'offline'
        else 'idle'
      end as status,
      a.status_note,
      a.status_at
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
