-- ============================================================================
-- 📊 트래픽 수집 — 공개 0편 채널 playlistId HTTP 404 건너뛰기 (2026-12-24 DS)
--   배경(실측): 어느 채널이든 공개 영상이 0편이면 YouTube Data API 가 uploads playlistId 조회에 HTTP 404
--     ("The playlist identified with the request's playlistId parameter cannot be found.")를 돌려주고,
--     yt_response() 가 예외를 던져 yt_step_videos 의 exception when others 가 배치 전체를 phase=-1 로 중단했다
--     → 6채널 전체 traffic_snapshots 갱신 실패(2026-12-24 17:59:53·18:14:23·18:15:02·18:18:52 4회 연속 실측 —
--       '오늘의 한 장' 기존 3편 비공개 전환 직후).
--   해결: 플레이리스트 응답 전용 app_private.yt_response_playlist(request_id) 신규 —
--     응답 없음(null)→null(대기) · HTTP 200→JSON · **HTTP 404→'{}'::jsonb(빈 목록으로 건너뜀)** · 그 밖→기존처럼 예외.
--     yt_step_videos 의 pl:<channel_id> 응답 1줄만 yt_response → yt_response_playlist 로 교체
--     → 404 채널은 items 없음 → [] 로 건너뛰고 나머지 채널 계속 수집. (모든 채널 0편이면 기존대로 '영상 id 없음' phase=-1)
--   · yt_step_videos 본문은 라이브 DB 정의(pg_get_functiondef 2026-12-24 18:38 실측) 그대로 — pl 응답 호출 1곳만 교체
--   · 적용: Supabase SQL 1회 실행(멱등 — create or replace). 실행은 카드 밖 운영 1회.
--   · 되돌리기: yt_step_videos 를 sql/012_traffic_tracking_5videos.sql 정의로 되돌리고 yt_response_playlist drop
--   · 확인(읽기): select phase, left(coalesce(error,''),80) from app_private.yt_sync_batch order by started_at desc limit 3;
--             → refresh_channel_traffic() 수동 새로고침 뒤 phase=3(done) · 공개 0편 채널이 있어도 6채널 스냅샷 생성
-- ============================================================================

create or replace function app_private.yt_response_playlist(p_request_id bigint)
returns jsonb language plpgsql security definer set search_path = '' as $function$
declare
  v_status int;
  v_content text;
begin
  -- 2026-12-24 DS: uploads 플레이리스트 응답 전용 — 공개 영상 0편이면 YouTube 가 HTTP 404 → 빈 목록('{}')으로 건너뛴다
  if p_request_id is null then return null; end if;
  select r.status_code, r.content into v_status, v_content
  from net._http_response as r where r.id = p_request_id;
  if v_status is null then return null; end if;
  if v_status = 404 then return '{}'::jsonb; end if;
  if v_status <> 200 then
    raise exception 'YouTube API HTTP % — %', v_status, left(coalesce(v_content, ''), 300);
  end if;
  return v_content::jsonb;
end;
$function$;

CREATE OR REPLACE FUNCTION app_private.yt_step_videos()
 RETURNS text
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  v_key text := app_private.yt_api_key();
  v_batch record;
  v_stats jsonb;
  v_pl jsonb;
  v_playlists jsonb := '{}'::jsonb;
  v_ids text[] := '{}';
  cfg record;
  v_rid bigint;
  v_total int;
  v_chunk text[];
  v_step text;
  i int;
begin
  select * into v_batch from app_private.yt_sync_batch where phase = 1 order by started_at desc limit 1;
  if not found then return 'no batch'; end if;

  begin
    v_stats := app_private.yt_response(
      (select request_id from app_private.yt_sync_request where batch_id = v_batch.batch_id and step = 'channels'));
    if v_stats is null then return 'waiting channels'; end if;

    for cfg in select * from app_private.yt_channels() order by ord loop
      -- 2026-12-24 DS: 플레이리스트 전용 응답 — 공개 영상 0편이면 YouTube 가 HTTP 404 를 돌려준다 → 빈 목록으로 건너뛰고 나머지 채널 계속
      v_pl := app_private.yt_response_playlist(
        (select request_id from app_private.yt_sync_request where batch_id = v_batch.batch_id and step = 'pl:' || cfg.channel_id));
      if v_pl is null then return 'waiting playlists'; end if;
      v_playlists := v_playlists || jsonb_build_object(cfg.channel_id, coalesce(v_pl->'items', '[]'::jsonb));
      v_ids := v_ids || array(
        select it->'contentDetails'->>'videoId'
        from jsonb_array_elements(coalesce(v_pl->'items', '[]'::jsonb)) as it
        where nullif(it->'contentDetails'->>'videoId', '') is not null
      );
    end loop;

    v_total := coalesce(array_length(v_ids, 1), 0);
    if v_total = 0 then
      update app_private.yt_sync_batch set phase = -1, error = '영상 id 없음' where batch_id = v_batch.batch_id;
      return 'empty';
    end if;

    -- videos.list 는 한 번에 50개까지(5채널 × 15편 = 75개 → 50 + 25)
    for i in 1..ceil(v_total / 50.0)::int loop
      v_step := 'videos' || i;
      v_chunk := v_ids[((i - 1) * 50 + 1) : least(i * 50, v_total)];
      v_rid := net.http_get(url :=
        'https://www.googleapis.com/youtube/v3/videos?part=snippet,statistics,contentDetails&id='
        || array_to_string(v_chunk, ',') || '&key=' || v_key);
      insert into app_private.yt_sync_request (batch_id, step, request_id)
      values (v_batch.batch_id, v_step, v_rid)
      on conflict (batch_id, step) do update set request_id = excluded.request_id, created_at = now();
    end loop;

    update app_private.yt_sync_batch
    set phase = 2, channel_stats = v_stats, playlists = v_playlists, video_ids = v_ids
    where batch_id = v_batch.batch_id;

    return 'videos requested(' || ceil(v_total / 50.0)::int || ')';
  exception when others then
    update app_private.yt_sync_batch set phase = -1, error = sqlerrm where batch_id = v_batch.batch_id;
    return 'failed: ' || sqlerrm;
  end;
end;
$function$

