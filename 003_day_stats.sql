-- 🏢 사무실 탭 '오늘 현황' — 하루(KST 00:00~현재) 지시 건수
-- 대표 요청(2026-12-13): "일 단위로 하루 전체 건수와 진행 건수 종료 건수도 카운트 되는 현황판"
-- 기준: 오늘 등록된 지시(created_at >= KST 오늘 00:00)의 현재 상태.
--       closed_any 는 등록일과 무관하게 오늘 '완료'로 바뀐 지시 수(참고용).

create or replace function public.get_day_stats()
returns table (
  day_kst text,
  created integer,
  in_progress integer,
  closed integer,
  closed_any integer
)
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_start timestamptz := date_trunc('day', now() at time zone 'Asia/Seoul') at time zone 'Asia/Seoul';
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;

  return query
    select
      to_char(v_start at time zone 'Asia/Seoul', 'YYYY-MM-DD'),
      (select count(*)::integer from public.tasks as t where t.created_at >= v_start),
      (select count(*)::integer from public.tasks as t
        where t.created_at >= v_start and t.status = 'in_progress'),
      (select count(*)::integer from public.tasks as t
        where t.created_at >= v_start and t.status in ('completed', 'rejected')),
      (select count(distinct e.task_id)::integer from public.task_events as e
        where e.created_at >= v_start and e.to_status = 'completed');
end;
$$;

revoke all on function public.get_day_stats() from public, anon;
grant execute on function public.get_day_stats() to authenticated;
