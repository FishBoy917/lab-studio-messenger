-- 📊 트래픽 추적 기준 개편: 쇼츠 최대 3편(D+7) · 롱폼 최대 2편(D+15)
--
-- 008 의 3단계 파이프라인(시작 → 영상 요청 → 마무리)은 그대로 두고 '선별 규칙'만 바꾼다.
--   · 업로드 재생목록에서 채널당 최근 15편을 후보로 받는다(전에는 3편).
--   · videos.list 에 contentDetails(영상 길이)를 함께 받아 180초 이하 = 쇼츠, 그보다 길면 롱폼.
--     (YouTube Data API 에 '쇼츠' 플래그가 없어 길이로 판별한다 — 2024-10 부터 쇼츠 상한 3분)
--   · 쇼츠: 공개 D+7 이내 최신 3편 / 롱폼: D+15 이내 최신 2편. 라이브·예약 방송은 뺀다.
--   · 기간 안에 한 편도 없으면 빈 카드가 되지 않도록 가장 최근 1편을 fallback:true 로 남긴다.
--   · videos.list 는 한 번에 50개까지 → 후보 75개를 50/25 두 번으로 나눠 던진다(할당량 2 units).
--   · 조회 합계 증감은 '지금 추적 중인 영상'만으로 센다(같은 영상의 증가분 + 새 영상의 조회수).
--     그래야 D+7·D+15 를 넘겨 목록에서 빠진 영상 때문에 '조회가 줄었다'로 잘못 보이지 않는다.
--
--   · 키 보관: Supabase Vault (이름 youtube_traffic_sync)
--   · 할당량: 실행 1회 8 units → 하루 48회 ≈ 384 units (무료 10,000 units), 비용 0원

create extension if not exists pg_cron;
create extension if not exists pg_net;

-- ---------- 유틸 ----------
create or replace function app_private.yt_clean_title(p_title text)
returns text language sql immutable as $$
  select left(btrim(coalesce(split_part(coalesce(p_title, ''), ' #', 1), '')), 110);
$$;

-- ISO8601 길이(PT45S / PT1M3S / PT1H2M3S / P1DT2H) → 초
-- (PostgreSQL ARE 는 비캡처 그룹 '(?:...)' 을 지원하지 않아 숫자+단위 조각을 모두 찾아 더한다)
create or replace function app_private.yt_duration_seconds(p_duration text)
returns int language sql immutable as $$
  select coalesce(sum(
    case m[2]
      when 'D' then m[1]::int * 86400
      when 'H' then m[1]::int * 3600
      when 'M' then m[1]::int * 60
      when 'S' then m[1]::int
    end), 0)
  from regexp_matches(coalesce(p_duration, ''), '([0-9]+)([DHMS])', 'g') as m;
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
    ('nyunkkambbak', '눈깜빡',         '@눈깜빡',         'UCqHDTgeNBG0yiUHdeBJaFbQ', 5);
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
  step text not null,                  -- 'channels' | 'pl:<channel_id>' | 'videos1' | 'videos2'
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

  -- 20분 넘게 응답이 안 온 배치는 실패로 정리하고, 새 배치를 만든다
  update app_private.yt_sync_batch
  set phase = -1, error = coalesce(error, '응답 지연으로 중단')
  where phase in (1, 2) and started_at < now() - interval '20 minutes';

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

  -- 후보 15편: 쇼츠 3편 + 롱폼 2편을 D+15 안에서 고르기에 충분한 폭
  for cfg in select * from app_private.yt_channels() order by ord loop
    v_rid := net.http_get(url :=
      'https://www.googleapis.com/youtube/v3/playlistItems?part=contentDetails&maxResults=15&playlistId=UU'
      || substr(cfg.channel_id, 3) || '&key=' || v_key);
    insert into app_private.yt_sync_request (batch_id, step, request_id)
    values (v_batch, 'pl:' || cfg.channel_id, v_rid);
  end loop;

  return v_batch;
end;
$$;

-- ---------- 2단계: 영상 요청 던지기 ----------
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
      v_pl := app_private.yt_response(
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
$$;

-- ---------- 선별 ----------
-- 후보(채널 업로드 최근 15편, kind/duration 포함)에서 화면에 남길 영상을 고른다.
--   쇼츠 D+7 이내 최신 3편 → 롱폼 D+15 이내 최신 2편 순서로 담고,
--   둘 다 없으면 가장 최근 1편을 fallback:true 로 남긴다(빈 카드 방지).
create or replace function app_private.yt_pick_videos(p_cands jsonb, p_today date)
returns jsonb language sql immutable as $$
  with ranked as (
    select e,
           row_number() over (partition by e->>'kind' order by e->>'published_ts' desc) as rn
    from jsonb_array_elements(coalesce(p_cands, '[]'::jsonb)) as e
    where (e->>'kind' = 'shorts' and (p_today - (e->>'published_at')::date) between 0 and 7)
       or (e->>'kind' = 'long'   and (p_today - (e->>'published_at')::date) between 0 and 15)
  ), picked as (
    select e, case e->>'kind' when 'shorts' then 1 else 2 end as grp
    from ranked
    where (e->>'kind' = 'shorts' and rn <= 3)
       or (e->>'kind' = 'long'   and rn <= 2)
  )
  select case
    when count(*) > 0 then jsonb_agg(e order by grp, e->>'published_ts' desc)
    else coalesce((
      select jsonb_agg(x.e || jsonb_build_object('fallback', true))
      from (
        select t.v as e from jsonb_array_elements(coalesce(p_cands, '[]'::jsonb)) as t(v)
        order by t.v->>'published_ts' desc
        limit 1
      ) x), '[]'::jsonb)
  end
  from picked;
$$;

-- ---------- 3단계: 마무리 ----------
create or replace function app_private.yt_finish_batch()
returns uuid language plpgsql security definer set search_path = '' as $$
declare
  v_batch record;
  v_vid_items jsonb := '[]'::jsonb;
  v_req int;
  v_got int;
  v_prev jsonb;
  v_prev_ch jsonb;
  v_channels jsonb := '[]'::jsonb;
  v_partners jsonb;
  v_item jsonb;
  v_meta jsonb;
  v_cands jsonb;
  v_tracked jsonb;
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
begin
  select * into v_batch from app_private.yt_sync_batch where phase = 2 order by started_at desc limit 1;
  if not found then return null; end if;

  begin
    select count(*) into v_req
    from app_private.yt_sync_request
    where batch_id = v_batch.batch_id and step like 'videos%';

    select count(*) into v_got
    from app_private.yt_sync_request r
    where r.batch_id = v_batch.batch_id and r.step like 'videos%'
      and app_private.yt_response(r.request_id) is not null;

    if v_req = 0 or v_got < v_req then return null; end if;

    select coalesce(jsonb_agg(e), '[]'::jsonb) into v_vid_items
    from app_private.yt_sync_request r
    cross join lateral jsonb_array_elements(coalesce(app_private.yt_response(r.request_id)->'items', '[]'::jsonb)) as e
    where r.batch_id = v_batch.batch_id and r.step like 'videos%';

    select t.payload into v_prev
    from public.traffic_snapshots as t order by t.captured_at desc, t.created_at desc limit 1;

    -- 채널 카드
    for cfg in select * from app_private.yt_channels() order by ord loop
      select e into v_item
      from jsonb_array_elements(coalesce(v_batch.channel_stats->'items', '[]'::jsonb)) as e
      where e->>'id' = cfg.channel_id;

      -- 후보: 채널 업로드 목록 순서대로, 라이브·예약 방송은 뺀다
      v_cands := '[]'::jsonb;
      for v_vv in
        select e from jsonb_array_elements(coalesce(v_batch.playlists->cfg.channel_id, '[]'::jsonb)) as e
      loop
        v_vid := v_vv->'contentDetails'->>'videoId';
        select e into v_meta
        from jsonb_array_elements(v_vid_items) as e
        where e->>'id' = v_vid;
        if v_meta is not null
           and coalesce(v_meta->'snippet'->>'liveBroadcastContent', 'none') not in ('live', 'upcoming') then
          v_cands := v_cands || jsonb_build_array(jsonb_build_object(
            'id', v_vid,
            'title', app_private.yt_clean_title(v_meta->'snippet'->>'title'),
            'views', coalesce((v_meta->'statistics'->>'viewCount')::int, 0),
            'published_at', to_char((v_meta->'snippet'->>'publishedAt')::timestamptz at time zone 'Asia/Seoul', 'YYYY-MM-DD'),
            'published_ts', v_meta->'snippet'->>'publishedAt',
            'duration_sec', app_private.yt_duration_seconds(v_meta->'contentDetails'->>'duration'),
            'kind', case when app_private.yt_duration_seconds(v_meta->'contentDetails'->>'duration') <= 180
                         then 'shorts' else 'long' end
          ));
        end if;
      end loop;

      -- 쇼츠 3편(D+7) + 롱폼 2편(D+15), 없으면 최근 1편 fallback
      v_tracked := app_private.yt_pick_videos(v_cands, v_today::date);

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

    -- 운영 평가: 증감은 '지금 추적 중인 영상'의 증가분(같은 영상 증가 + 새 영상 조회수)으로 센다.
    with now_ch as (
      select e->>'key' as key, e->>'name' as name, e->'videos' as videos,
             coalesce((select sum((v->>'views')::int) from jsonb_array_elements(e->'videos') v), 0) as now_views
      from jsonb_array_elements(v_channels) as e
    ), prev_ch as (
      select e->>'key' as key, e->'videos' as videos
      from jsonb_array_elements(coalesce(v_prev->'channels', '[]'::jsonb)) as e
    )
    select n.name, n.now_views,
           coalesce((select sum((v->>'views')::int
                     - coalesce((select (pv->>'views')::int from jsonb_array_elements(p.videos) pv
                                 where pv->>'id' = v->>'id'), 0))
                     from jsonb_array_elements(n.videos) v), 0) as gained
    into v_top
    from now_ch n join prev_ch p on p.key = n.key
    order by 3 desc
    limit 1;

    if v_top is null then
      select e->>'name' as name,
             coalesce((select sum((v->>'views')::int) from jsonb_array_elements(e->'videos') v), 0) as now_views,
             null::int as gained
      into v_top
      from jsonb_array_elements(v_channels) as e
      order by 2 desc
      limit 1;
    end if;

    v_up := case
      when v_top is null then ''
      when v_top.gained is null then format('%s %s회(신규)', v_top.name, to_char(v_top.now_views, 'FM999,999,999'))
      when v_top.gained > 0 then format('%s %s회(▲+%s)', v_top.name, to_char(v_top.now_views, 'FM999,999,999'), to_char(v_top.gained, 'FM999,999,999'))
      when v_top.gained = 0 then format('%s %s회(— 0)', v_top.name, to_char(v_top.now_views, 'FM999,999,999'))
      else format('%s %s회(▼%s)', v_top.name, to_char(v_top.now_views, 'FM999,999,999'), to_char(v_top.gained, 'FM999,999,999'))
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
           || '추적 영상은 쇼츠 최대 3편(공개 D+7 이내)·롱폼 최대 2편(D+15 이내)을 최신순으로 보여 주고, '
           || '기간 안에 영상이 없으면 가장 최근 1편을 남깁니다(쇼츠 = 180초 이하). '
           || '제휴 3사(인포크·쿠팡·알리) 수치는 API로 받을 수 없어 직전 스냅샷 값을 이어받습니다.';

    v_payload := jsonb_build_object(
      'captured_at', to_char(now() at time zone 'Asia/Seoul', 'YYYY-MM-DD"T"HH24:MI:SS') || '+09:00',
      'day_kst', v_today,
      'source', 'YouTube Data API v3 자동 · Supabase 스케줄(30분)',
      'note', v_note,
      'tracking', jsonb_build_object(
        'shorts', jsonb_build_object('max', 3, 'days', 7, 'max_seconds', 180),
        'long', jsonb_build_object('max', 2, 'days', 15)
      ),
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

revoke all on function app_private.yt_pick_videos(jsonb, date) from public;
revoke all on function app_private.yt_start_batch() from public;
revoke all on function app_private.yt_step_videos() from public;
revoke all on function app_private.yt_finish_batch() from public;
revoke all on function app_private.yt_collect() from public;

-- 스케줄은 008 과 동일(이미 있으면 그대로 둔다)
select cron.unschedule('youtube-traffic-start')
where exists (select 1 from cron.job where jobname = 'youtube-traffic-start');
select cron.unschedule('youtube-traffic-collect')
where exists (select 1 from cron.job where jobname = 'youtube-traffic-collect');

select cron.schedule('youtube-traffic-start',   '*/30 * * * *', $$select app_private.yt_start_batch()$$);
select cron.schedule('youtube-traffic-collect', '* * * * *',    $$select app_private.yt_collect()$$);
