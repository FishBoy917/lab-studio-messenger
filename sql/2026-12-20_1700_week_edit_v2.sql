-- ============================================================================
-- 🕒 주간 시간표(#week) RPC v2 — schedule_move_once · schedule_delete_once · schedule_emergency (2026-12-20)
--   ① schedule_move_once  : 완료·실행 중·재시도 대기 슬롯은 이동 금지 / 오늘은 지금+30분 이후 시각만 허용
--   ② schedule_delete_once: 완료·실행 중·재시도 대기 슬롯은 삭제 금지 / 오늘 지난 미실행·건너뜀 슬롯 삭제 허용
--   ③ schedule_emergency  : 빈 주제는 필수 채널(vector·lighthouse)만 차단, 나머지는 빈 주제 허용
-- ============================================================================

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

  -- 과거 날짜 금지 / 오늘은 지금 + 30분 이후 시각만 허용
  if p_date < v_today then
    raise exception '과거 날짜는 변경할 수 없습니다' using errcode = '22023';
  end if;
  if p_date = v_today and p_start_min < v_current_time + 30 then
    raise exception '오늘은 지금부터 30분 이후 시각으로만 변경할 수 있습니다' using errcode = '22023';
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

  -- 완료·실행 중·재시도 대기 슬롯은 이동 금지 (failed 는 허용)
  if exists (
    select 1 from public.schedule_runs
    where slot_key = p_slot_key and run_date = p_date and attempt = 1
      and status in ('done','partial','running','retry')
  ) then
    raise exception '이미 완료되었거나 실행 중인 슬롯은 시간을 변경할 수 없습니다' using errcode = '22023';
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
      p_start_min, v_new_end, v_plan.title, coalesce(v_plan.detail, '{}'::jsonb) || jsonb_build_object(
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
  v_c1 integer := 0;
  v_c2 integer := 0;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 시간표를 수정할 수 있습니다' using errcode = '42501';
  end if;

  -- 과거 날짜 금지 (오늘 지난 시각은 삭제 허용 — 미실행·건너뜀 정리)
  if p_date < v_today then
    raise exception '과거 날짜는 삭제할 수 없습니다' using errcode = '22023';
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

  -- 완료·실행 중·재시도 대기 슬롯은 삭제 금지 (failed 는 허용)
  if exists (
    select 1 from public.schedule_runs
    where slot_key = p_slot_key and run_date = p_date and attempt = 1
      and status in ('done','partial','running','retry')
  ) then
    raise exception '이미 완료되었거나 실행 중인 슬롯은 삭제할 수 없습니다' using errcode = '22023';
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

create or replace function public.schedule_emergency(
  p_date date, p_start_min smallint, p_channel text, p_channel_name text, p_topic text, p_memo text default ''::text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_topic text := btrim(coalesce(p_topic, ''));
  v_memo text := btrim(coalesce(p_memo, ''));
  v_channel text := btrim(coalesce(p_channel, ''));
  v_channel_name text := btrim(coalesce(p_channel_name, ''));
  v_hour integer;
  v_dow smallint;
  v_end smallint;
  v_n integer := 1;
  v_key text;
  v_task uuid;
  v_link text := '';
  v_time text;
  v_title_task text;
  v_title_slot text;
  v_sep text;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;
  if p_date is null then
    raise exception '날짜가 필요합니다' using errcode = '22023';
  end if;
  if p_start_min is null or p_start_min < 0 or p_start_min > 1380 then
    raise exception '시작 시각은 00:00~23:00 사이여야 합니다' using errcode = '22023';
  end if;
  if v_channel not in ('gakkeum','vector','lighthouse','comma','nyunkkambbak','commafinds') then
    raise exception '알 수 없는 채널입니다: %', v_channel using errcode = '22023';
  end if;
  -- 빈 주제는 필수 채널(vector·lighthouse)만 차단 — 나머지 채널은 자동 주제·자동 소싱 채널
  if v_topic = '' and v_channel in ('vector','lighthouse') then
    raise exception '주제 또는 뉴스 링크를 입력해 주세요' using errcode = '22023';
  end if;
  if v_channel_name = '' then
    v_channel_name := case v_channel
      when 'gakkeum' then '가끔,상추'
      when 'vector' then '벡터 라이더 랩'
      when 'lighthouse' then '등대지기'
      when 'comma' then '쉼표의자리'
      when 'nyunkkambbak' then '눈깜빡'
      when 'commafinds' then '쉼표 직구템'
    end;
  end if;

  v_hour := p_start_min / 60;
  v_dow := extract(isodow from p_date)::smallint;
  v_end := least(p_start_min + 60, 1439)::smallint;
  v_time := lpad(v_hour::text, 2, '0') || ':' || lpad((p_start_min % 60)::text, 2, '0');
  if v_topic ~* '^https?://' then
    v_link := v_topic;
  end if;

  v_sep := case when v_topic = '' then '' else ' — ' end;
  v_title_task := left('[긴급 영상제작] ' || v_channel_name || v_sep || v_topic, 190);
  v_sep := case when v_topic = '' then '' else ' · ' end;
  v_title_slot := left('[긴급] ' || v_channel_name || v_sep || v_topic, 120);

  v_key := 'emg-' || to_char(p_date, 'YYYYMMDD') || '-' || lpad(v_hour::text, 2, '0') || '00';
  while exists (select 1 from public.schedule_plan as sp where sp.slot_key = v_key) loop
    v_n := v_n + 1;
    v_key := 'emg-' || to_char(p_date, 'YYYYMMDD') || '-' || lpad(v_hour::text, 2, '0') || '00-' || v_n;
  end loop;

  insert into public.tasks (title, description, status, assignee, created_by)
  values (
    v_title_task,
    '■ 긴급 편성 (주간 시간표 빈 슬롯에서 등록)' || E'\n'
      || '- 일시: ' || to_char(p_date, 'YYYY-MM-DD') || ' ' || v_time || '~'
      || lpad((v_end / 60)::text, 2, '0') || ':' || lpad((v_end % 60)::text, 2, '0') || E'\n'
      || '- 채널: ' || v_channel_name || ' (' || v_channel || ')' || E'\n'
      || '- 주제/뉴스 링크: ' || case when v_topic = '' then '(비움 — 자동 주제·자동 소싱)' else v_topic end || E'\n'
      || '- 한 줄 메모: ' || case when v_memo = '' then '(없음)' else v_memo end || E'\n'
      || '- 슬롯: ' || v_key,
    'pending', '루다', auth.uid()
  )
  returning id into v_task;

  insert into public.schedule_plan
    (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category, assignee,
     action_name, grace_min, judged, sort_order, enabled, once_date)
  values (
    v_key, 'slot', 'work', array[v_dow], p_start_min, v_end,
    v_title_slot,
    jsonb_build_object(
      'emergency', true,
      'date', to_char(p_date, 'YYYY-MM-DD'),
      'channel', v_channel,
      'channel_name', v_channel_name,
      'topic', v_topic,
      'link', v_link,
      'memo', v_memo,
      'task_id', v_task::text,
      'runner', 'server',
      'handler', 'produce',
      'note', case when v_memo = '' then '긴급 편성' else '긴급 편성 · ' || v_memo end
    ),
    '긴급제작', '루다', '', 90, true, (1000 + v_hour)::smallint, true, p_date
  );

  return jsonb_build_object(
    'slot_key', v_key,
    'task_id', v_task::text,
    'run_date', to_char(p_date, 'YYYY-MM-DD'),
    'start_min', p_start_min,
    'end_min', v_end,
    'channel', v_channel,
    'channel_name', v_channel_name
  );
end;
$$;

revoke all on function public.schedule_move_once(text, date, smallint) from public, anon;
grant execute on function public.schedule_move_once(text, date, smallint) to authenticated;

revoke all on function public.schedule_delete_once(text, date) from public, anon;
grant execute on function public.schedule_delete_once(text, date) to authenticated;

revoke all on function public.schedule_emergency(date, smallint, text, text, text, text) from public, anon;
grant execute on function public.schedule_emergency(date, smallint, text, text, text, text) to authenticated;
