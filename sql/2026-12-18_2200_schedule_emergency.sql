-- ============================================================================
-- 🗓️ [W1] 긴급 영상제작 편성 — schedule_plan.once_date + schedule_emergency() RPC
-- 2026-12-18 22:00 KST · 루다 (handoff 📅-w1-영상제작-주간-스케줄표-개발-검수-완주)
-- 모아 #81df558b · 마크 #d08f6da5 스펙 검증 합의 반영:
--   · KST 날짜 경계: 프론트 js/week.js 가 KST(UTC+9) 날짜만 계산해 p_date·p_week_start 를 넘긴다.
--   · schedule_runs 에 attempt>1 이 섞여도 화면은 (attempt desc, done 우선) 최신 기록을 표시한다(get_schedule_week 상태는 기존 그대로 attempt=1).
-- 1) schedule_plan.once_date — 특정 날짜 하루만 유효한 슬롯(긴급 편성). null 이면 weekdays 로 매주 반복.
-- 2) get_schedule_week(date) — days join 에 once_date 조건 추가(그 날짜에만 노출).
-- 3) schedule_emergency(p_date, p_start_min, p_channel, p_channel_name, p_topic, p_memo)
--    — 대표 화면에서 호출(security definer + is_representative()). public.tasks(제작 대기열) +
--      public.schedule_plan(주간 시간표 슬롯)을 한 번에 만들고 jsonb 로 돌려준다.
-- ============================================================================

alter table public.schedule_plan
  add column if not exists once_date date;

comment on column public.schedule_plan.once_date is
  '긴급 편성처럼 특정 날짜 하루만 유효한 슬롯의 날짜(YYYY-MM-DD). null 이면 weekdays 로 매주 반복.';

-- 1) get_schedule_week — once_date 반영(반환 타입 동일, create or replace)
create or replace function public.get_schedule_week(p_week_start date)
returns table (
  slot_key text,
  kind text,
  layer text,
  weekday smallint,
  run_date date,
  start_min smallint,
  end_min smallint,
  title text,
  category text,
  assignee text,
  judged boolean,
  state text,
  run_started_at timestamptz,
  run_finished_at timestamptz,
  run_note text,
  run_link text,
  run_source text,
  run_status text,
  run_tries smallint,
  run_retry_at timestamptz
)
language plpgsql
stable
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
  left join public.schedule_runs as r
         on r.slot_key = p.slot_key and r.run_date = d.run_date and r.attempt = 1
  left join last_run as lr on lr.slot_key = p.slot_key
  where p.enabled
    and (p.kind <> 'always' or d.run_date = v_today)
  order by p.sort_order, d.run_date;
end;
$$;

revoke all on function public.get_schedule_week(date) from public, anon;
grant execute on function public.get_schedule_week(date) to authenticated;

-- 2) 긴급 영상제작 편성 RPC ------------------------------------------------
create or replace function public.schedule_emergency(
  p_date date,
  p_start_min smallint,
  p_channel text,
  p_channel_name text,
  p_topic text,
  p_memo text default ''
)
returns jsonb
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
  if v_topic = '' then
    raise exception '주제 또는 뉴스 링크를 입력해 주세요' using errcode = '22023';
  end if;
  if v_channel not in ('gakkeum','vector','lighthouse','comma','nyunkkambbak','commafinds') then
    raise exception '알 수 없는 채널입니다: %', v_channel using errcode = '22023';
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

  -- slot_key: emg-YYYYMMDD-HHMM (같은 날짜·시각에 이미 있으면 -2, -3 …)
  v_key := 'emg-' || to_char(p_date, 'YYYYMMDD') || '-' || lpad(v_hour::text, 2, '0') || '00';
  while exists (select 1 from public.schedule_plan as sp where sp.slot_key = v_key) loop
    v_n := v_n + 1;
    v_key := 'emg-' || to_char(p_date, 'YYYYMMDD') || '-' || lpad(v_hour::text, 2, '0') || '00-' || v_n;
  end loop;

  -- 제작 대기열: public.tasks (담당 루다 · pending)
  insert into public.tasks (title, description, status, assignee, created_by)
  values (
    left('[긴급 영상제작] ' || v_channel_name || ' — ' || v_topic, 190),
    '■ 긴급 편성 (주간 시간표 빈 슬롯에서 등록)' || E'\n'
      || '- 일시: ' || to_char(p_date, 'YYYY-MM-DD') || ' ' || v_time || '~'
      || lpad((v_end / 60)::text, 2, '0') || ':' || lpad((v_end % 60)::text, 2, '0') || E'\n'
      || '- 채널: ' || v_channel_name || ' (' || v_channel || ')' || E'\n'
      || '- 주제/뉴스 링크: ' || v_topic || E'\n'
      || '- 한 줄 메모: ' || case when v_memo = '' then '(없음)' else v_memo end || E'\n'
      || '- 슬롯: ' || v_key,
    'pending', '루다', auth.uid()
  )
  returning id into v_task;

  -- 주간 시간표: public.schedule_plan (그 날짜 하루만 — once_date)
  insert into public.schedule_plan
    (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category, assignee,
     action_name, grace_min, judged, sort_order, enabled, once_date)
  values (
    v_key, 'slot', 'work', array[v_dow], p_start_min, v_end,
    left('[긴급] ' || v_channel_name || ' · ' || v_topic, 120),
    jsonb_build_object(
      'emergency', true,
      'date', to_char(p_date, 'YYYY-MM-DD'),
      'channel', v_channel,
      'channel_name', v_channel_name,
      'topic', v_topic,
      'link', v_link,
      'memo', v_memo,
      'task_id', v_task::text,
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

revoke all on function public.schedule_emergency(date, smallint, text, text, text, text) from public, anon;
grant execute on function public.schedule_emergency(date, smallint, text, text, text, text) to authenticated;
