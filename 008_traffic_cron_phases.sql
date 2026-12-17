-- 📊 30분 자동 트래픽 수집 — Supabase 안에서 끝내는 스케줄 (3단계 파이프라인)
--
-- 왜 3단계인가: pg_net 은 요청을 큐에 넣고 응답을 비동기로 받는다. 같은 트랜잭션 안에서는
-- 응답이 오지 않으므로(요청은 커밋 후 워커가 보낸다) 한 함수에서 기다릴 수 없다.
--   · 시작(cron */30):  channels.list 1회 + playlistItems.list 5회를 던지고 요청 id를 저장
--   · 수집(cron * * * * *): 응답이 온 배치를 이어받아 videos.list 1회를 던진다(응답은 다음 tick)
--   · 마무리(같은 tick의 앞단계): videos 응답으로 payload 를 만들어 traffic_snapshots 에 insert
-- 수집 tick 은 HTTP 를 하지 않을 때 조회 2번뿐이라 무료 부담이 없다. 할당량은 시작 단계에서만 소모.
--
--   · 키 보관: Supabase Vault (이름 youtube_traffic_sync)
--   · 할당량: 실행 1회 7 units → 하루 48회 ≈ 336 units (무료 10,000 units), 비용 0원
--   · 추적 영상: 직전 스냅샷의 영상(최대 2편)을 이어받고 그 뒤 새 영상만 남는 자리에 채운다.

create extension if not exists pg_cron;
create extension if not exists pg_net;

-- ---------- 유틸 ----------
create or replace function app_private.yt_clean_title(p_title text)
returns text language sql immutable as $$
  select left(btrim(coalesce(split_part(coalesce(p_title, ''), ' #', 1), '')), 110);
$$;

create or replace function app_private.yt_title_key(p_title text)
returns text language sql immutable as $$
  select left(regexp_replace(coalesce(p_title, ''), '[^[:alnum:]]', '', 'g'), 18);
$$;

create or replace function app_private.yt_channels()
returns table (key text, name text, handle text, channel_id text, ord int)
language sql immutable as $$
  values
    ('gakkeum',      '가끔,상추',      '@가끔상추',      'UC4cqE3L9TfqJet5bYw94_Pg', 1),
    ('vector',       '벡터 라이더 랩', '@VectorRider3',  'UCTicoh7kANjvtllDUFQTXPw', 2),
    ('lighthouse',   '등대지기',       '@등대지기-c4m',  'UC_wwkLHzkaAxx60A_gKkhWw', 3),
    ('comma',        '쉼표의자리',     '@쉼표의자리',     'UCf5tkvHC-PSgkOIvhtiQSZw', 4),
    ('nyunkkambbak', '눈깜빡',         '@눈깜빡',         'UCqHDTgeNBG0yiUHdeBJaFbQ', 5),
    ('commafinds',   'Comma Finds',    '@commafinds',    'UCmbeAtkv7MmivSkjZ2QqJ6w', 6);
$$;

create or replace function app_private.yt_api_key()
returns text language sql security definer set search_path = '' as $$
  select decrypted_secret from vault.decrypted_secrets where name = 'youtube_traffic_sync';
$$;

-- pg_net 응답 1건(아직 안 왔으면 null)
create or replace function app_private.yt_response(p_request_id bigint)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_status int;
  v_content text;
begin
  if p_request_id is null then return null; end if;
  select r.status_code, r.content into v_status, v_content
  from net._http_response as r where r.id = p_request_id;
  if v_status is null then return null; end if;
  if v_status <> 200 then
    raise exception 'YouTube API HTTP % — %', v_status, left(coalesce(v_content, ''), 300);
  end if;
  return v_content::jsonb;
end;
$$;

-- ---------- 배치 상태 ----------
create table if not exists app_private.yt_sync_batch (
  batch_id uuid primary key default gen_random_uuid(),
  started_at timestamptz not null default now(),
  phase int not null default 1,        -- 1=요청 던짐, 2=영상 요청 던짐, 3=완료, -1=실패
  channel_stats jsonb,
  playlists jsonb,
  video_ids text[],
  error text,
  snapshot_id uuid
);
revoke all on app_private.yt_sync_batch from public;

create table if not exists app_private.yt_sync_request (
  batch_id uuid not null references app_private.yt_sync_batch (batch_id) on delete cascade,
  step text not null,                  -- 'channels' | 'pl:<channel_id>' | 'videos'
  request_id bigint not null,
  created_at timestamptz not null default now(),
  primary key (batch_id, step)
);
revoke all on app_private.yt_sync_request from public;

-- ---------- 1단계: 요청 던지기 (매시 0·30분) ----------
create or replace function app_private.yt_start_batch()
returns uuid language plpgsql security definer set search_path = '' as $$
declare
  v_key text := app_private.yt_api_key();
  v_batch uuid;
  cfg record;
  v_rid bigint;
begin
  if v_key is null or v_key = '' then
    raise exception 'Vault 에 youtube_traffic_sync 키가 없습니다';
  end if;

  -- 앞선 배치가 아직 진행 중이면 겹쳐 만들지 않는다
  if exists (select 1 from app_private.yt_sync_batch
             where phase in (1, 2) and started_at > now() - interval '20 minutes') then
    return null;
  end if;

  insert into app_private.yt_sync_batch default values returning batch_id into v_batch;

  v_rid := net.http_get(url :=
    'https://www.googleapis.com/youtube/v3/channels?part=statistics,contentDetails&id='
    || (select string_agg(channel_id, ',' order by ord) from app_private.yt_channels())
    || '&key=' || v_key);
  insert into app_private.yt_sync_request (batch_id, step, request_id) values (v_batch, 'channels', v_rid);

  for cfg in select * from app_private.yt_channels() order by ord loop
    v_rid := net.http_get(url :=
      'https://www.googleapis.com/youtube/v3/playlistItems?part=contentDetails&maxResults=3&playlistId=UU'
      || substr(cfg.channel_id, 3) || '&key=' || v_key);
    insert into app_private.yt_sync_request (batch_id, step, request_id)
    values (v_batch, 'pl:' || cfg.channel_id, v_rid);
  end loop;

  return v_batch;
end;
$$;

-- ---------- 2단계: 영상 요청 던지기 / 3단계: 완료된 것 먼저 마무리 ----------
create or replace function app_private.yt_step_videos()
returns text language plpgsql security definer set search_path = '' as $$
declare
  v_key text := app_private.yt_api_key();
  v_batch record;
  v_stats jsonb;
  v_pl jsonb;
  v_playlists jsonb := '{}'::jsonb;
  v_ids text[] := '{}';
  cfg record;
  v_rid bigint;
  v_resp jsonb;
begin
  select * into v_batch from app_private.yt_sync_batch where phase = 1 order by started_at desc limit 1;
  if not found then return 'no batch'; end if;

  begin
    v_stats := app_private.yt_response(
      (select request_id from app_private.yt_sync_request where batch_id = v_batch.batch_id and step = 'channels'));
    if v_stats is null then return 'waiting channels'; end if;

    for cfg in select * from app_private.yt_channels() order by ord loop
      v_pl := app_private.yt_response(
        (select request_id from app_private.yt_sync_request where batch_id = v_batch.batch_id and step = 'pl:' || cfg.channel_id));
      if v_pl is null then return 'waiting playlists'; end if;
      v_playlists := v_playlists || jsonb_build_object(cfg.channel_id, coalesce(v_pl->'items', '[]'::jsonb));
      v_ids := v_ids || array(
        select it->'contentDetails'->>'videoId'
        from jsonb_array_elements(coalesce(v_pl->'items', '[]'::jsonb)) as it
      );
    end loop;

    if coalesce(array_length(v_ids, 1), 0) = 0 then
      update app_private.yt_sync_batch set phase = -1, error = '영상 id 없음' where batch_id = v_batch.batch_id;
      return 'empty';
    end if;

    v_rid := net.http_get(url :=
      'https://www.googleapis.com/youtube/v3/videos?part=snippet,statistics&id='
      || array_to_string(v_ids, ',') || '&key=' || v_key);
    insert into app_private.yt_sync_request (batch_id, step, request_id)
    values (v_batch.batch_id, 'videos', v_rid)
    on conflict (batch_id, step) do update set request_id = excluded.request_id, created_at = now();

    update app_private.yt_sync_batch
    set phase = 2, channel_stats = v_stats, playlists = v_playlists, video_ids = v_ids
    where batch_id = v_batch.batch_id;

    return 'videos requested';
  exception when others then
    update app_private.yt_sync_batch set phase = -1, error = sqlerrm where batch_id = v_batch.batch_id;
    return 'failed: ' || sqlerrm;
  end;
end;
$$;

create or replace function app_private.yt_finish_batch()
returns uuid language plpgsql security definer set search_path = '' as $$
declare
  v_batch record;
  v_vid_resp jsonb;
  v_prev jsonb;
  v_prev_ch jsonb;
  v_channels jsonb := '[]'::jsonb;
  v_partners jsonb;
  v_item jsonb;
  v_candidates jsonb;
  v_tracked jsonb;
  v_fresh jsonb;
  v_newest text;
  v_vv jsonb;
  v_vid text;
  v_today text := to_char((now() at time zone 'Asia/Seoul')::date, 'YYYY-MM-DD');
  v_top record;
  v_fresh_low int := 0;
  v_new_today int := 0;
  v_min_fresh int;
  v_revenue numeric := 0;
  v_up text;
  v_warn text;
  v_next text;
  v_note text;
  v_payload jsonb;
  v_id uuid;
  cfg record;
  pv jsonb;
  cv jsonb;
begin
  select * into v_batch from app_private.yt_sync_batch where phase = 2 order by started_at desc limit 1;
  if not found then return null; end if;

  begin
    v_vid_resp := app_private.yt_response(
      (select request_id from app_private.yt_sync_request where batch_id = v_batch.batch_id and step = 'videos'));
    if v_vid_resp is null then return null; end if;

    select t.payload into v_prev
    from public.traffic_snapshots as t order by t.captured_at desc, t.created_at desc limit 1;

    -- 채널 카드
    for cfg in select * from app_private.yt_channels() order by ord loop
      select e into v_item
      from jsonb_array_elements(coalesce(v_batch.channel_stats->'items', '[]'::jsonb)) as e
      where e->>'id' = cfg.channel_id;

      v_candidates := '[]'::jsonb;
      for v_vv in
        select e from jsonb_array_elements(coalesce(v_batch.playlists->cfg.channel_id, '[]'::jsonb)) as e
      loop
        v_vid := v_vv->'contentDetails'->>'videoId';
        select e into v_vv
        from jsonb_array_elements(coalesce(v_vid_resp->'items', '[]'::jsonb)) as e
        where e->>'id' = v_vid;
        if v_vv is not null then
          v_candidates := v_candidates || jsonb_build_array(jsonb_build_object(
            'id', v_vid,
            'title', app_private.yt_clean_title(v_vv->'snippet'->>'title'),
            'views', coalesce((v_vv->'statistics'->>'viewCount')::int, 0),
            'published_at', to_char((v_vv->'snippet'->>'publishedAt')::timestamptz at time zone 'Asia/Seoul', 'YYYY-MM-DD'),
            'published_ts', v_vv->'snippet'->>'publishedAt'
          ));
        end if;
      end loop;

      v_prev_ch := null;
      if v_prev is not null then
        select e into v_prev_ch from jsonb_array_elements(coalesce(v_prev->'channels', '[]'::jsonb)) as e
        where e->>'key' = cfg.key;
      end if;

      v_tracked := '[]'::jsonb;
      if v_prev_ch is not null then
        for pv in select e from jsonb_array_elements(coalesce(v_prev_ch->'videos', '[]'::jsonb)) as e limit 2 loop
          for cv in select e from jsonb_array_elements(v_candidates) as e loop
            if not exists (select 1 from jsonb_array_elements(v_tracked) t where t->>'id' = cv->>'id')
               and (
                 (nullif(pv->>'id', '') is not null and pv->>'id' = cv->>'id')
                 or (nullif(pv->>'id', '') is null and app_private.yt_title_key(pv->>'title') <> ''
                     and left(app_private.yt_title_key(pv->>'title'), 14) = left(app_private.yt_title_key(cv->>'title'), 14))
               )
            then
              v_tracked := v_tracked || jsonb_build_array(cv);
              exit;
            end if;
          end loop;
        end loop;
      end if;

      if jsonb_array_length(v_tracked) = 0 then
        v_tracked := coalesce((
          select jsonb_agg(e) from (select e from jsonb_array_elements(v_candidates) as e limit 1) s), '[]'::jsonb);
      else
        select max(e->>'published_ts') into v_newest from jsonb_array_elements(v_tracked) as e;
        select coalesce(jsonb_agg(e order by e->>'published_ts' desc), '[]'::jsonb) into v_fresh
        from jsonb_array_elements(v_candidates) as e
        where e->>'published_ts' > v_newest
          and not exists (select 1 from jsonb_array_elements(v_tracked) t where t->>'id' = e->>'id');

        v_tracked := coalesce((
          select jsonb_agg(e) from (
            select e from jsonb_array_elements(v_fresh) as e
            limit greatest(0, 2 - jsonb_array_length(v_tracked))) s), '[]'::jsonb) || v_tracked;
      end if;

      v_channels := v_channels || jsonb_build_array(jsonb_build_object(
        'key', cfg.key,
        'name', cfg.name,
        'handle', cfg.handle,
        'channel_id', cfg.channel_id,
        'subs_total', coalesce((v_item->'statistics'->>'subscriberCount')::int, 0),
        'views_total', coalesce((v_item->'statistics'->>'viewCount')::int, 0),
        'video_count', coalesce((v_item->'statistics'->>'videoCount')::int, 0),
        'videos', v_tracked
      ));
    end loop;

    -- 제휴 3사: 직전 값 이어받기('이월' 표시는 지운다)
    v_partners := v_prev->'partners';
    if v_partners is null or jsonb_typeof(v_partners) <> 'object' then
      v_partners := '{"inpock":{"total":102,"clicks":0},"coupang":{"revenue_krw":0,"clicks":6},'
                    '"aliexpress":{"external_clicks":15,"est_usd":16.14,"note":"본인 구매 제외 · 정산 전"}}'::jsonb;
    else
      select jsonb_object_agg(
               x.k,
               case when jsonb_typeof(x.v) = 'object' and x.v ? 'note'
                 then jsonb_set(x.v, '{note}', to_jsonb(btrim(regexp_replace(x.v->>'note', '\s*\([^)]*(이월|값)[^)]*\)', '', 'g'))))
                 else x.v end)
      into v_partners
      from jsonb_each(v_partners) as x(k, v);
    end if;

    -- 운영 평가 3줄
    with now_sum as (
      select e->>'key' as key, e->>'name' as name,
             coalesce((select sum((v->>'views')::int) from jsonb_array_elements(e->'videos') v), 0) as now_views
      from jsonb_array_elements(v_channels) as e
    ), prev_sum as (
      select e->>'key' as key,
             coalesce((select sum((v->>'views')::int) from jsonb_array_elements(e->'videos') v), 0) as views
      from jsonb_array_elements(coalesce(v_prev->'channels', '[]'::jsonb)) as e
    )
    select n.name, n.now_views, (n.now_views - p.views) as diff
    into v_top
    from now_sum n join prev_sum p on p.key = n.key
    order by (n.now_views - p.views) desc
    limit 1;

    if v_top is null then
      select e->>'name',
             coalesce((select sum((v->>'views')::int) from jsonb_array_elements(e->'videos') v), 0),
             null::int
      into v_top
      from jsonb_array_elements(v_channels) as e
      order by 2 desc
      limit 1;
    end if;

    v_up := case
      when v_top is null then ''
      when v_top.diff is null then format('%s %s회(신규)', v_top.name, to_char(v_top.now_views, 'FM999,999,999'))
      when v_top.diff > 0 then format('%s %s회(▲+%s)', v_top.name, to_char(v_top.now_views, 'FM999,999,999'), to_char(v_top.diff, 'FM999,999,999'))
      when v_top.diff = 0 then format('%s %s회(— 0)', v_top.name, to_char(v_top.now_views, 'FM999,999,999'))
      else format('%s %s회(▼%s)', v_top.name, to_char(v_top.now_views, 'FM999,999,999'), to_char(v_top.diff, 'FM999,999,999'))
    end;

    select count(*) filter (where e->>'published_at' = v_today and (vv->>'views')::int < 30),
           count(*) filter (where e->>'published_at' = v_today),
           min((vv->>'views')::int) filter (where e->>'published_at' = v_today and (vv->>'views')::int < 30)
    into v_fresh_low, v_new_today, v_min_fresh
    from jsonb_array_elements(v_channels) as e, jsonb_array_elements(e->'videos') as vv;

    v_revenue := coalesce((v_partners#>>'{coupang,revenue_krw}')::numeric, 0);

    v_warn := case
      when v_fresh_low > 0 then format('오늘 공개 %s편 초반 %s회 — 1시간 관찰', v_fresh_low, to_char(v_min_fresh, 'FM999,999,999'))
      when v_revenue = 0 then format('제휴 확정 수익 0원 — 알리 예상 $%s(정산 전)',
                                     to_char(coalesce((v_partners#>>'{aliexpress,est_usd}')::numeric, 0), 'FM999990.00'))
      else '제휴 확정 수익 발생 — 정산 주기 확인' end;

    v_next := case
      when v_new_today > 0 then format('신규 %s편 추적 중 — 30분마다 자동 갱신', v_new_today)
      else '30분마다 YouTube API 자동 갱신' end;

    v_note := 'YouTube Data API v3 공개 통계를 30분마다 Supabase 스케줄(pg_cron)로 자동 수집합니다. '
           || '조회수는 API 값(스튜디오와 수 분 차이 가능), 구독·영상 수는 채널 전체 기준입니다. '
           || '추적 영상은 직전 스냅샷에서 이어받고 새로 공개된 영상만 덧붙입니다. '
           || '제휴 3사(인포크·쿠팡·알리) 수치는 API로 받을 수 없어 직전 스냅샷 값을 이어받습니다.';

    v_payload := jsonb_build_object(
      'captured_at', to_char(now() at time zone 'Asia/Seoul', 'YYYY-MM-DD"T"HH24:MI:SS') || '+09:00',
      'day_kst', v_today,
      'source', 'YouTube Data API v3 자동 · Supabase 스케줄(30분)',
      'note', v_note,
      'channels', v_channels,
      'partners', v_partners,
      'eval_summary', jsonb_build_object('up', v_up, 'warn', v_warn, 'next', v_next)
    );

    insert into public.traffic_snapshots (captured_at, day_kst, source, note, payload)
    values (now(), (now() at time zone 'Asia/Seoul')::date,
            'YouTube Data API v3 자동 · Supabase 스케줄(30분)', v_note, v_payload)
    returning id into v_id;

    update app_private.yt_sync_batch
    set phase = 3, snapshot_id = v_id
    where batch_id = v_batch.batch_id;

    delete from net._http_response where created < now() - interval '1 hour';
    delete from app_private.yt_sync_batch where started_at < now() - interval '2 days';

    return v_id;
  exception when others then
    update app_private.yt_sync_batch set phase = -1, error = sqlerrm where batch_id = v_batch.batch_id;
    return null;
  end;
end;
$$;

-- 매분 도는 수집기: 완료 가능한 배치를 먼저 마무리하고, 다음 배치를 영상 단계로 넘긴다.
create or replace function app_private.yt_collect()
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_done uuid;
  v_step text;
begin
  v_done := app_private.yt_finish_batch();
  v_step := app_private.yt_step_videos();
  return jsonb_build_object('finished', v_done, 'step', v_step);
end;
$$;

revoke all on function app_private.yt_start_batch() from public;
revoke all on function app_private.yt_step_videos() from public;
revoke all on function app_private.yt_finish_batch() from public;
revoke all on function app_private.yt_collect() from public;

-- 이전 1함수 방식 정리
select cron.unschedule('youtube-traffic-sync')
where exists (select 1 from cron.job where jobname = 'youtube-traffic-sync');
drop function if exists app_private.sync_youtube_traffic();

-- 스케줄
select cron.unschedule('youtube-traffic-start')
where exists (select 1 from cron.job where jobname = 'youtube-traffic-start');
select cron.unschedule('youtube-traffic-collect')
where exists (select 1 from cron.job where jobname = 'youtube-traffic-collect');

select cron.schedule('youtube-traffic-start',   '*/30 * * * *', $$select app_private.yt_start_batch()$$);
select cron.schedule('youtube-traffic-collect', '* * * * *',    $$select app_private.yt_collect()$$);
