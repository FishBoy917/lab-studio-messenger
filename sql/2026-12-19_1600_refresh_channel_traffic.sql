create or replace function public.refresh_channel_traffic()
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_batch uuid;
  v_phase int;
  v_step jsonb;
  v_latest uuid;
  v_at timestamptz;
begin
  if auth.uid() is null then
    raise exception '로그인이 필요합니다' using errcode = '28000';
  end if;
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;

  select b.batch_id into v_batch
    from app_private.yt_sync_batch b
   where b.phase in (1, 2) and b.started_at > now() - interval '5 minutes'
   order by b.started_at desc limit 1;
  if v_batch is null then
    v_batch := app_private.yt_start_batch();
  end if;
  if v_batch is null then
    select b.batch_id into v_batch
      from app_private.yt_sync_batch b
     where b.phase in (1, 2) and b.started_at > now() - interval '20 minutes'
     order by b.started_at desc limit 1;
  end if;
  if v_batch is null then
    return jsonb_build_object('done', false, 'failed', true, 'phase', null,
      'error', '수집 배치를 시작하지 못했습니다');
  end if;

  v_step := app_private.yt_collect();

  select phase into v_phase from app_private.yt_sync_batch where batch_id = v_batch;
  select s.id, s.captured_at into v_latest, v_at
    from public.traffic_snapshots s
   order by s.captured_at desc limit 1;

  return jsonb_build_object(
    'done', coalesce(v_phase, 0) = 3,
    'failed', coalesce(v_phase, 0) = -1,
    'phase', v_phase,
    'snapshot_id', v_latest,
    'captured_at', v_at,
    'step', v_step
  );
end;
$$;

comment on function public.refresh_channel_traffic() is
  '채널 트래픽 [새로고침] — YouTube Data API v3 최신 수치를 한 단계씩 수집(app_private.yt_*)해 새 스냅샷으로 저장한다. 대표만 실행.';

revoke all on function public.refresh_channel_traffic() from public, anon;
grant execute on function public.refresh_channel_traffic() to authenticated;
