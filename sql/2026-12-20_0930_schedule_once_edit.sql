-- ============================================================================
-- 🕒 주간 시간표 그 날짜·그 요일 한정 시간 변경 + 삭제 (2026-12-20)
--   대표님 지시·정식 위임 2026-12-20 07:3x — 정규 주간 반복 전체를 건드리지 않고,
--   딱 그 요일·그 날짜 슬롯에 한해서만 시/분 시간 이동(앞뒤 30분 충돌 차단) 및 삭제 구현.
--   적용: schedule_plan.skip_dates 컬럼 + schedule_move_once/schedule_delete_once RPC.
-- ============================================================================

-- 1) schedule_plan 에 예외 날짜 컬럼 추가
alter table public.schedule_plan add column if not exists skip_dates date[] not null default '{}';
comment on column public.schedule_plan.skip_dates is
  '이 날짜들에는 정규 반복 슬롯을 노출·실행하지 않는다(그 날짜 한정 삭제·이동용).';

-- 2) get_schedule_week 수정 — skip_dates 조건 추가 (기존 20컬럼 반환 유지)
create or replace function public.get_schedule_week(p_week_start date)
returns table (
  slot_key text, kind text, layer text, weekday smallint, run_date date, 
  start_min smallint, end_min smallint, title text, category text, assignee text,
  judged boolean, state text, run_started_at timestamptz, run_finished_at timestamptz,
  run_note text, run_link text, run_source text, run_status text, 
  run_tries smallint, run_retry_at timestamptz
)
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_now timestamptz := now();
  v_today date := (now() at time zone 'Asia/Seoul')::date;
  v_week_start date := p_week_start - ((extract(isodow from p_week_start)::int) - 1);
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;

  return query
  with days as (
    select 
      extract(isodow from d.run_date)::smallint as weekday,
      d.run_date
    from generate_series(
      v_week_start::timestamp,
      (v_week_start + 6)::timestamp,
      interval '1 day'
    ) as d(run_date)
  ),
  last_run as (
    select 
      r.slot_key,
      max(r.run_date) as last_date
    from public.schedule_runs as r
    where r.run_date < v_today
    group by r.slot_key
  )
  select
    p.slot_key, p.kind, p.layer, d.weekday, d.run_date,
    p.start_min, p.end_min, p.title, p.category, p.assignee,
    p.judged,
    case
      when r.status = 'done' then 'done'
      when r.status = 'partial' then 'partial'
      when r.status = 'skipped' then 'rest'
      when r.status = 'failed' then 'failed'
      when r.status = 'missed' then 'missed'
      when p.start_min is null then 'always'
      when p.judged and (d.run_date + (p.end_min + p.grace_min) * interval '1 minute') < v_now
        then 'missed'
      when p.start_min is not null and (d.run_date + p.start_min * interval '1 minute') <= v_now
        then 'pending'
      else 'planned'
    end as state,
    r.started_at, r.finished_at, r.note, r.link_url, r.source,
    r.status, r.tries, r.next_retry_at
  from public.schedule_plan as p
  join days as d on d.weekday = any(p.weekdays)
    and (p.once_date is null or p.once_date = d.run_date)
    and not (d.run_date = any(coalesce(p.skip_dates,'{}'::date[])))
  left join public.schedule_runs as r on
    r.slot_key = p.slot_key and r.run_date = d.run_date and r.attempt = 1
  left join last_run as lr on lr.slot_key = p.slot_key
  where p.enabled and (p.kind <> 'always' or d.run_date = v_today)
  order by p.sort_order, d.run_date;
end;
$$;

-- 3) RPC schedule_move_once — 그 날짜·그 요일 한정 시간 변경
create or replace function public.schedule_move_once(
  p_slot_key text, p_date date, p_start_min smallint
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_plan record;
  v_length smallint;
  v_new_end smallint;
  v_conflict record;
  v_new_key text;
  v_suffix integer := 1;
  v_now timestamptz := now();
  v_today date := (now() at time zone 'Asia/Seoul')::date;
  v_current_time smallint := (extract(hour from (now() at time zone 'Asia/Seoul')) * 60 + extract(minute from (now() at time zone 'Asia/Seoul')))::smallint;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 시간표를 수정할 수 있습니다' using errcode = '42501';
  end if;

  -- 기본 입력 검증
  if p_date < v_today or (p_date = v_today and p_start_min <= v_current_time) then
    raise exception '과거 날짜/시각은 변경할 수 없습니다' using errcode = '22023';
  end if;
  if p_start_min < 0 or p_start_min > 1380 then
    raise exception '시작 시각은 0~1380(23:00) 사이여야 합니다' using errcode = '22023';
  end if;

  -- 대상 슬롯 확인
  select into v_plan *
  from public.schedule_plan
  where slot_key = p_slot_key
    and enabled
    and (once_date is null or once_date = p_date)
    and extract(isodow from p_date)::smallint = any(weekdays)
    and not (p_date = any(coalesce(skip_dates,'{}'::date[])))

  -- 오늘 슬롯이 이미 지난 경우 삭제 금지
  if p_date = v_today and v_plan.start_min <= v_current_time then
    raise exception '이미 지난 슬롯은 삭제할 수 없습니다' using errcode = '22023';
  end if;
    and not (p_date = any(coalesce(skip_dates,'{}'::date[])))

  -- 오늘 슬롯이 이미 지난 경우 삭제 금지
  if p_date = v_today and v_plan.start_min <= v_current_time then
    raise exception '이미 지난 슬롯은 삭제할 수 없습니다' using errcode = '22023';
  end if;
    and not (p_date = any(coalesce(skip_dates,'{}'::date[])))
  limit 1;
  if not found then
    raise exception '대상 슬롯을 찾을 수 없습니다' using errcode = 'P0002';
  end if;

  -- 오늘 슬롯이 이미 지난 경우 삭제 금지
  if p_date = v_today and v_plan.start_min <= v_current_time then
    raise exception '이미 지난 슬롯은 삭제할 수 없습니다' using errcode = '22023';
  end if;

  -- 길이 유지, 종료 시각 계산
  v_length := v_plan.end_min - v_plan.start_min;
  v_new_end := p_start_min + v_length;
  if v_new_end > 1439 then
    raise exception '24시를 넘습니다' using errcode = '22023';
  end if;

  -- 30분 충돌 검사
  select into v_conflict p.title, p.start_min
  from public.schedule_plan p
  where p.slot_key <> p_slot_key
    and p.enabled
    and (p.once_date is null or p.once_date = p_date)
    and extract(isodow from p_date)::smallint = any(p.weekdays)
    and not (p_date = any(coalesce(p.skip_dates,'{}'::date[])))
    and (p.kind = 'publish' or p.category in ('제작','긴급제작','공개'))
    and abs(p_start_min - p.start_min) < 30
  limit 1;
  if found then
    raise exception '시간 충돌: % %시%분', v_conflict.title,
      lpad((v_conflict.start_min / 60)::text, 2, '0'), lpad((v_conflict.start_min % 60)::text, 2, '0')
      using errcode = '22023';
  end if;

  -- 적용
  if v_plan.once_date is not null then
    -- 일회성 행은 직접 수정
    update public.schedule_plan
    set start_min = p_start_min, end_min = v_new_end, updated_at = v_now
    where slot_key = p_slot_key and once_date = p_date;
    v_new_key := p_slot_key;
  else
    -- 정규 반복행은 skip_dates 추가 + 새 행 생성
    update public.schedule_plan
    set skip_dates = (select array_agg(distinct x) from unnest(skip_dates || p_date) x),
        updated_at = v_now
    where slot_key = p_slot_key;

    -- 고유한 새 slot_key 생성
    v_new_key := p_slot_key || '@' || to_char(p_date, 'YYYYMMDD');
    while exists (select 1 from public.schedule_plan where slot_key = v_new_key) loop
      v_suffix := v_suffix + 1;
      v_new_key := p_slot_key || '@' || to_char(p_date, 'YYYYMMDD') || '-' || v_suffix;
    end loop;

    insert into public.schedule_plan (
      slot_key, kind, layer, weekdays, start_min, end_min, title, detail,
      category, assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates
    ) values (
      v_new_key, v_plan.kind, v_plan.layer, array[extract(isodow from p_date)::smallint],
      p_start_min, v_new_end, v_plan.title, v_plan.detail || jsonb_build_object(
        'moved_from', p_slot_key, 'moved_at', v_now
      ),
      v_plan.category, v_plan.assignee, v_plan.action_name, v_plan.grace_min, v_plan.judged,
      v_plan.sort_order, true, p_date, '{}'::date[]
    );
  end if;

  -- 연결된 task 일시 갱신 (있으면)
  if v_plan.detail ? 'task_id' then
    update public.tasks
    set description = regexp_replace(
      description,
      '\d{1,2}:\d{2}~\d{1,2}:\d{2}',
      lpad((p_start_min / 60)::text, 2, '0') || ':' || lpad((p_start_min % 60)::text, 2, '0') || '~' ||
      lpad((v_new_end / 60)::text, 2, '0') || ':' || lpad((v_new_end % 60)::text, 2, '0')
    )
    where id = (v_plan.detail->>'task_id')::uuid;
  end if;

  return jsonb_build_object(
    'ok', true, 'slot_key', v_new_key, 'run_date', p_date,
    'start_min', p_start_min, 'end_min', v_new_end
  );
end;
$$;

-- 4) RPC schedule_delete_once — 그 날짜·그 요일 한정 삭제
create or replace function public.schedule_delete_once(
  p_slot_key text, p_date date
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_plan record;
  v_now timestamptz := now();
  v_today date := (now() at time zone 'Asia/Seoul')::date;
  v_current_time smallint := (extract(hour from (now() at time zone 'Asia/Seoul')) * 60 + extract(minute from (now() at time zone 'Asia/Seoul')))::smallint;
  v_task_count integer := 0;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 시간표를 수정할 수 있습니다' using errcode = '42501';
  end if;

  -- 기본 입력 검증
  if p_date < v_today or (p_date = v_today and (
    select count(*) from public.schedule_runs
    where slot_key = p_slot_key and run_date = p_date and attempt = 1
      and status in ('done', 'running')
  ) > 0) then
    raise exception '이미 실행된 슬롯은 삭제할 수 없습니다' using errcode = '22023';
  end if;

  -- 대상 슬롯 확인
  select into v_plan *
  from public.schedule_plan
  where slot_key = p_slot_key
    and enabled
    and (once_date is null or once_date = p_date)
    and extract(isodow from p_date)::smallint = any(weekdays)
    and not (p_date = any(coalesce(skip_dates,'{}'::date[])))
  limit 1;
  if not found then
    raise exception '대상 슬롯을 찾을 수 없습니다' using errcode = 'P0002';
  end if;

  -- 적용
  if v_plan.once_date is not null then
    -- 일회성 행은 삭제
    delete from public.schedule_plan
    where slot_key = p_slot_key and once_date = p_date;
  else
    -- 정규 반복행은 skip_dates 추가
    update public.schedule_plan
    set skip_dates = (select array_agg(distinct x) from unnest(skip_dates || p_date) x),
        updated_at = v_now
    where slot_key = p_slot_key;
  end if;

  -- 연결된 대기 tasks 취소
  if v_plan.detail ? 'task_id' then
    update public.tasks
    set status = 'cancelled', updated_at = v_now
    where id = (v_plan.detail->>'task_id')::uuid and status = 'pending'
    returning 1 into v_task_count;

    if v_task_count > 0 then
      insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, details)
      values (
        (v_plan.detail->>'task_id')::uuid, 'status_changed', 'pending', 'cancelled', 'agent',
        jsonb_build_object(
          'note', '주간 시간표 슬롯 삭제',
          'slot_key', p_slot_key,
          'from', 'pending',
          'to', 'cancelled'
        )
      );
    end if;
  end if;

  -- description 에 slot_key 포함된 pending tasks 취소
  with cancelled as (
    update public.tasks
    set status = 'cancelled', updated_at = v_now
    where status = 'pending' and description like '%' || p_slot_key || '%'
    returning id
  )
  select count(*) into v_task_count from cancelled;

  if v_task_count > 0 then
    insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, details)
    select
      id, 'status_changed', 'pending', 'cancelled', 'agent',
      jsonb_build_object(
        'note', '주간 시간표 슬롯 삭제',
        'slot_key', p_slot_key,
        'from', 'pending',
        'to', 'cancelled'
      )
    from cancelled;
  end if;

  return jsonb_build_object(
    'ok', true, 'slot_key', p_slot_key, 'run_date', p_date,
    'deleted', case when v_plan.once_date is not null then 'plan' else 'skip_date' end,
    'tasks_cancelled', coalesce(v_task_count, 0)
  );
end;
$$;

-- 권한 설정
revoke all on function public.schedule_move_once(text, date, smallint) from public, anon;
grant execute on function public.schedule_move_once(text, date, smallint) to authenticated;

revoke all on function public.schedule_delete_once(text, date) from public, anon;
grant execute on function public.schedule_delete_once(text, date) to authenticated;
