-- ============================================================================
-- 🕒 주간 시간표 그 날짜·그 요일 한정 시간 변경 + 삭제 (2026-12-20)
--   적용: schedule_plan.skip_dates 컬럼 + get_schedule_week(skip_dates) + schedule_move_once / schedule_delete_once RPC
-- ============================================================================

-- 1) schedule_plan 에 예외 날짜 컬럼 추가
alter table public.schedule_plan add column if not exists skip_dates date[] not null default '{}';
comment on column public.schedule_plan.skip_dates is
  '이 날짜들에는 정규 반복 슬롯을 노출·실행하지 않는다(그 날짜 한정 삭제·이동용).';

-- 2) get_schedule_week — 기존 함수(20컬럼 반환) 본문 그대로, join 에 skip_dates 조건 한 줄만 추가
CREATE OR REPLACE FUNCTION public.get_schedule_week(p_week_start date)
 RETURNS TABLE(slot_key text, kind text, layer text, weekday smallint, run_date date, start_min smallint, end_min smallint, title text, category text, assignee text, judged boolean, state text, run_started_at timestamp with time zone, run_finished_at timestamp with time zone, run_note text, run_link text, run_source text, run_status text, run_tries smallint, run_retry_at timestamp with time zone)
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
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
    select (d)::date as run_date,
           extract(isodow from d)::smallint as weekday
    from generate_series(v_week_start, v_week_start + 6, interval '1 day') as d
  ),
  last_run as (
    select r.slot_key, max(coalesce(r.finished_at, r.started_at, r.created_at)) as last_fin
    from public.schedule_runs as r
    where r.status in ('done', 'partial')
    group by r.slot_key
  )
  select
    p.slot_key, p.kind, p.layer, d.weekday, d.run_date,
    p.start_min, p.end_min, p.title, p.category, p.assignee, p.judged,
    case
      when r.status in ('done', 'partial') then 'done'
      when r.status in ('running', 'retry') then 'pending'
      when r.status = 'failed' then 'failed'
      when r.status = 'skipped' then 'rest'
      when p.kind = 'always' then
        case
          when lr.last_fin is null then 'planned'
          when v_now - lr.last_fin <= interval '3 hours' then 'done'
          when v_now - lr.last_fin <= interval '6 hours' then 'pending'
          else 'missed'
        end
      when p.judged is not true then 'planned'
      when v_now < ((d.run_date + make_interval(mins => p.start_min))::timestamp at time zone 'Asia/Seoul') then 'planned'
      when v_now <= ((d.run_date + make_interval(mins => p.end_min + p.grace_min))::timestamp at time zone 'Asia/Seoul') then 'pending'
      else 'missed'
    end as state,
    r.started_at, r.finished_at, r.note, r.link_url, r.source,
    r.status, r.tries, r.next_retry_at
  from public.schedule_plan as p
  join days as d on d.weekday = any (p.weekdays)
         and (p.once_date is null or p.once_date = d.run_date)
         and not (d.run_date = any(coalesce(p.skip_dates,'{}'::date[])))
  left join public.schedule_runs as r
         on r.slot_key = p.slot_key and r.run_date = d.run_date and r.attempt = 1
  left join last_run as lr on lr.slot_key = p.slot_key
  where p.enabled
    and (p.kind <> 'always' or d.run_date = v_today)
  order by p.sort_order, d.run_date;
end;
$function$;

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

  -- 기본 입력 검증: 오늘은 새 시작 시각이 지금보다 이후여야 한다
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
  limit 1;
  if not found then
    raise exception '대상 슬롯을 찾을 수 없습니다' using errcode = 'P0002';
  end if;

  -- 길이 유지, 종료 시각 계산
  v_length := v_plan.end_min - v_plan.start_min;
  v_new_end := p_start_min + v_length;
  if v_new_end > 1439 then
    raise exception '24시를 넘습니다' using errcode = '22023';
  end if;

  -- 30분 충돌 검사 (그 날짜에 유효한 다른 영상 제작·공개 계열 슬롯)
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
    update public.schedule_plan
    set start_min = p_start_min, end_min = v_new_end, updated_at = v_now
    where slot_key = p_slot_key and once_date = p_date;
    v_new_key := p_slot_key;
  else
    update public.schedule_plan
    set skip_dates = (select array_agg(distinct x) from unnest(skip_dates || p_date) x),
        updated_at = v_now
    where slot_key = p_slot_key;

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
  v_c1 integer := 0;
  v_c2 integer := 0;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 시간표를 수정할 수 있습니다' using errcode = '42501';
  end if;

  -- 기본 입력 검증
  if p_date < v_today then
    raise exception '과거 날짜는 삭제할 수 없습니다' using errcode = '22023';
  end if;
  if exists (
    select 1 from public.schedule_runs
    where slot_key = p_slot_key and run_date = p_date and attempt = 1
      and status in ('done', 'running')
  ) then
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

  -- 오늘 슬롯은 시작 시각 전에만 삭제 허용
  if p_date = v_today and v_plan.start_min <= v_current_time then
    raise exception '이미 지난 슬롯은 삭제할 수 없습니다' using errcode = '22023';
  end if;

  -- 적용
  if v_plan.once_date is not null then
    delete from public.schedule_plan
    where slot_key = p_slot_key and once_date = p_date;
  else
    update public.schedule_plan
    set skip_dates = (select array_agg(distinct x) from unnest(skip_dates || p_date) x),
        updated_at = v_now
    where slot_key = p_slot_key;
  end if;

  -- 연결된 대기 tasks 취소 (detail.task_id)
  if v_plan.detail ? 'task_id' then
    update public.tasks
    set status = 'cancelled', updated_at = v_now
    where id = (v_plan.detail->>'task_id')::uuid and status = 'pending';
    get diagnostics v_c1 = row_count;

    if v_c1 > 0 then
      insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, details)
      values (
        (v_plan.detail->>'task_id')::uuid, 'status_changed', 'pending', 'cancelled', 'agent',
        jsonb_build_object('note', '주간 시간표 슬롯 삭제', 'slot_key', p_slot_key, 'from', 'pending', 'to', 'cancelled')
      );
    end if;
  end if;

  -- description 에 slot_key 문자열이 들어간 대기 tasks 도 취소
  with cancelled as (
    update public.tasks
    set status = 'cancelled', updated_at = v_now
    where status = 'pending' and position(p_slot_key in description) > 0
    returning id
  )
  select count(*) into v_c2 from cancelled;

  if v_c2 > 0 then
    insert into public.task_events (task_id, event_type, from_status, to_status, actor_type, details)
    select
      id, 'status_changed', 'pending', 'cancelled', 'agent',
      jsonb_build_object('note', '주간 시간표 슬롯 삭제', 'slot_key', p_slot_key, 'from', 'pending', 'to', 'cancelled')
    from cancelled;
  end if;

  return jsonb_build_object(
    'ok', true, 'slot_key', p_slot_key, 'run_date', p_date,
    'deleted', case when v_plan.once_date is not null then 'plan' else 'skip_date' end,
    'tasks_cancelled', v_c1 + v_c2
  );
end;
$$;

-- 5) 권한 설정
revoke all on function public.schedule_move_once(text, date, smallint) from public, anon;
grant execute on function public.schedule_move_once(text, date, smallint) to authenticated;

revoke all on function public.schedule_delete_once(text, date) from public, anon;
grant execute on function public.schedule_delete_once(text, date) to authenticated;
