-- 📊 채널 운영 평가(eval_summary) — 0원 규칙 기반 변동·정체 표시 전환
-- 대상: 30분 자동 스냅샷(traffic_snapshots)의 eval_summary 필드.
-- 로직:
--   1. 직전 스냅샷 대비 급변 채널 1곳을 'up'으로 표시.
--   2. 제휴 클릭(coupang, aliexpress)이 7일간 0이면 'stale'로 표시(병목 문구 차단).
--   3. 그 외는 'next'로 표시.
--
-- 주의: 이 함수는 008_traffic_cron_phases.sql 의 yt_finish_batch 함수에서 호출됩니다.
--       기존 008 파일은 수정하지 않고, 이 함수만 새로 작성하여 기존 로직에 통합되도록 합니다.

create or replace function public.update_eval_summary(p_current_snapshot jsonb)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_prev jsonb;
  v_channels jsonb;
  v_partners jsonb;
  v_current_channels jsonb := coalesce(p_current_snapshot->'channels', '[]'::jsonb);
  v_current_partners jsonb := coalesce(p_current_snapshot->'partners', '{}'::jsonb);
  v_today text := to_char((now() at time zone 'Asia/Seoul')::date, 'YYYY-MM-DD');
  v_top record;
  v_up text;
  v_warn text;
  v_next text;
  v_revenue numeric;
  v_stale_coupang boolean;
  v_stale_aliexpress boolean;
  v_last_click_coupang timestamptz;
  v_last_click_aliexpress timestamptz;
begin
  -- 직전 스냅샷 조회
  select t.payload into v_prev
  from public.traffic_snapshots as t
  order by t.captured_at desc, t.created_at desc
  limit 1;

  -- 채널 운영 평가 (up)
  with now_sum as (
    select e->>'key' as key, e->>'name' as name,
           coalesce((select sum((v->>'views')::int) from jsonb_array_elements(e->'videos') v), 0) as now_views
    from jsonb_array_elements(v_current_channels) as e
  ), prev_sum as (
    select e->>'key' as key,
           coalesce((select sum((v->>'views')::int) from jsonb_array_elements(e->'videos') v), 0) as views
    from jsonb_array_elements(coalesce(v_prev->'channels', '[]'::jsonb)) as e
  )
  select n.name, (n.now_views - p.views) as diff
  into v_top
  from now_sum n join prev_sum p on p.key = n.key
  order by (n.now_views - p.views) desc
  limit 1;

  if v_top is null then
    select e->>'name'
    into v_top
    from jsonb_array_elements(v_current_channels) as e
    order by coalesce((select sum((v->>'views')::int) from jsonb_array_elements(e->'videos') v), 0) desc
    limit 1;
  end if;

  v_up := case
    when v_top is null then ''
    when v_top.diff is null then format('%s (신규)', v_top.name)
    when v_top.diff > 0 then format('%s (▲+%s)', v_top.name, v_top.diff)
    when v_top.diff = 0 then format('%s (— 0)', v_top.name)
    else format('%s (▼%s)', v_top.name, v_top.diff)
  end;

  -- 제휴 클릭 추적 (7일간 클릭 없으면 stale)
  v_stale_coupang := true;
  v_stale_aliexpress := true;
  if v_prev is not null and v_prev ? 'partners' then
    select max(captured_at) into v_last_click_coupang
    from public.traffic_snapshots
    where payload->'partners'->'coupang'->>'clicks' is not null
      and (payload->'partners'->'coupang'->>'clicks')::int > 0
      and captured_at >= now() - interval '7 days';
    if v_last_click_coupang is not null then v_stale_coupang := false; end if;

    select max(captured_at) into v_last_click_aliexpress
    from public.traffic_snapshots
    where payload->'partners'->'aliexpress'->>'clicks' is not null
      and (payload->'partners'->'aliexpress'->>'clicks')::int > 0
      and captured_at >= now() - interval '7 days';
    if v_last_click_aliexpress is not null then v_stale_aliexpress := false; end if;
  end if;

  -- 제휴 수익 (0원 규칙)
  v_revenue := coalesce((v_current_partners#>>'{coupang,revenue_krw}')::numeric, 0);

  -- 다음 단계 (next)
  if v_stale_coupang and v_stale_aliexpress then
    v_next := '제휴 클릭 없음 · 다음 단계 확인';
  elsif v_revenue = 0 then
    v_next := '제휴 수익 0원 · 다음 단계 확인';
  else
    v_next := '제휴 수익 발생 · 다음 단계 확인';
  end if;

  -- 경고 (warn)
  v_warn := case
    when v_stale_coupang then '쿠팡 제휴 클릭 없음(7일)'
    when v_stale_aliexpress then '알리 제휴 클릭 없음(7일)'
    when v_revenue = 0 then '쿠팡 제휴 수익 0원'
    else '' end;

  return jsonb_build_object(
    'up', v_up,
    'warn', v_warn,
    'next', v_next
  );
end;
$$;
