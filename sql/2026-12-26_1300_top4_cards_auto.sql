-- ============================================================================
-- 📊 관제실 상단 4개 카드 자동화 — DB 함수 2개 교체 (2026-12-26 TOP4 · SQL-1)
--
--   대표님 지시(2026-12-26 11:25 KST): "상단 4개 카드 자동화" 의뢰서 — 알리 주문 API + sns_logs 실집계.
--   이 파일이 하는 일(멱등 — 두 번 실행해도 같다):
--     1) public.get_channel_counts() — SNS 카운트를 ⓐ 옛 수동 표(public.channel_counts)에서
--        ⓑ 자동 게시 성공 기록(public.sns_logs · status='posted') 실집계로 바꾼다.
--          · 인스타 = platform='instagram' · 스레드 = platform='threads' · 유튜브 = platform='youtube'(고정댓글)
--          · 합계 total = posted 전체 건수 · updated_at = posted 마지막 기록 시각(created_at 최댓값)
--          · 기존 키 youtube_community 는 그대로 두고 youtube 키를 함께 내보낸다(화면 호환).
--          · 등록 상품 수(products: coupang·aliexpress)는 그대로 — commerce_products 활성 상품 기준 자동.
--        ※ public.channel_counts 표·행은 지우지 않는다(되돌리기용 · 지금은 화면이 읽지 않는다).
--     2) app_private.yt_finish_batch() — 스냅샷 '집계 기준·비고'(payload.note) 문장 1곳만 정정.
--          "제휴 3사(인포크·쿠팡·알리) 수치는 API로 받을 수 없어 직전 스냅샷 값을 이어받습니다."
--        → 알리 주문 건수·예상 수익 자동 갱신 · 쿠팡은 수동 확인 · SNS 는 sns_logs 자동 게시 기록 집계.
--        함수 본문은 sql/2026-12-24_yt_finish_batch_manual_source.sql(라이브 정의 그대로)에서 이 문장만 바꿨다.
--        partners 이월 로직(직전 스냅샷 partners 를 그대로 물려받음)은 바꾸지 않는다 —
--        워커(mw_partner_stats.sync_aliexpress)가 최신 스냅샷 partners.aliexpress 를 바꿔 끼우면 새 스냅샷도 그 값을 이어받는다.
--
--   적용: Supabase SQL 1회 실행(멱등 — create or replace). 카드 밖 운영 1회.
--   되돌리기:
--     1) get_channel_counts() — sql/2026-12-25_1800_inpock_removal.sql 의 정의 재실행(channel_counts 수동 표 기준)
--     2) yt_finish_batch()   — sql/2026-12-24_yt_finish_batch_manual_source.sql 재실행(옛 문장)
--   실행 뒤 확인(읽기):
--     select public.get_channel_counts();
--       -- 기대: sns.total 29 · instagram 1 · threads 24 · youtube 4 · youtube_community 4 · source "sns_logs"
--       --       (2026-12-26 11:10 KST 실측 sns_logs posted 29건 기준 — 이후 게시가 늘면 그만큼 커진다)
--     select count(*) filter (where status = 'posted') as posted,
--            count(*) filter (where status = 'posted' and platform = 'instagram') as ig,
--            count(*) filter (where status = 'posted' and platform = 'threads') as th,
--            count(*) filter (where status = 'posted' and platform = 'youtube') as yt
--       from public.sns_logs;                                  -- get_channel_counts() 의 sns 와 같은 값
--     select coalesce(payload->'partners'->'aliexpress'->>'note','') as note,
--            left(coalesce(payload->>'note',''), 60) as head_note
--       from public.traffic_snapshots order by created_at desc limit 1;
-- ============================================================================

-- 1) get_channel_counts() — SNS 를 sns_logs 게시 성공 기록 실집계로 (2026-12-26 TOP4)
create or replace function public.get_channel_counts()
returns jsonb
language sql
security definer
set search_path = ''
stable
as $$
  with prod as (
    select
      count(*) filter (where active and affiliate_platform = 'coupang') as coupang,
      count(*) filter (where active and affiliate_platform = 'aliexpress') as aliexpress,
      max(updated_at) filter (where active) as updated_at
    from public.commerce_products
  ),
  sns as (
    select
      count(*) filter (where platform = 'instagram') as instagram,
      count(*) filter (where platform = 'threads') as threads,
      count(*) filter (where platform = 'youtube') as youtube,
      count(*) as total,
      max(created_at) as updated_at
    from public.sns_logs
    where status = 'posted'
  )
  select jsonb_build_object(
    'products', jsonb_build_object(
      'coupang', prod.coupang,
      'aliexpress', prod.aliexpress,
      'updated_at', prod.updated_at
    ),
    'sns', jsonb_build_object(
      'instagram', sns.instagram,
      'threads', sns.threads,
      'youtube', sns.youtube,
      'youtube_community', sns.youtube,
      'total', sns.total,
      'source', 'sns_logs',
      'updated_at', sns.updated_at
    )
  )
  from prod, sns;
$$;

comment on function public.get_channel_counts() is
  '자체 허브(commerce_products 활성 상품)의 쿠팡·알리 등록 상품 수와 SNS 자동 게시 성공 기록(sns_logs posted — 인스타·스레드·유튜브 고정댓글)을 한 번에 돌려준다. (2026-12-26 TOP4 — SNS 를 channel_counts 수동 표에서 sns_logs 실집계로 전환)';

revoke all on function public.get_channel_counts() from public;
grant execute on function public.get_channel_counts() to anon, authenticated;

-- 2) app_private.yt_finish_batch() — 스냅샷 '집계 기준·비고' 문장 1곳 정정 (2026-12-26 TOP4)
--    (나머지 본문은 sql/2026-12-24_yt_finish_batch_manual_source.sql 과 같다)
CREATE OR REPLACE FUNCTION app_private.yt_finish_batch()
 RETURNS uuid
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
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
      when v_new_today > 0 then format('신규 %s편 추적 중 — 수동 새로고침 시 갱신', v_new_today)
      else '수동 새로고침 시 YouTube API 갱신' end;

    v_note := 'YouTube Data API v3 공개 통계를 수동 새로고침으로 수집합니다. '
           || '조회수는 API 값(스튜디오와 수 분 차이 가능), 구독·영상 수는 채널 전체 기준입니다. '
           || '추적 영상은 쇼츠 최대 3편(공개 D+7 이내)·롱폼 최대 2편(D+15 이내)을 최신순으로 보여 주고, '
           || '기간 안에 영상이 없으면 가장 최근 1편을 남깁니다(쇼츠 = 180초 이하). '
           || '알리 제휴 주문 건수·예상 수익은 알리 주문 조회로 09·14·20시 자동 갱신하고(최신 스냅샷 partners.aliexpress 를 직전 값으로 이어받음), '
           || '쿠팡 파트너스 실적은 승인 전이라 수동 확인입니다. SNS 활동은 자동 게시 성공 기록(sns_logs)을 바로 셉니다.';

    v_payload := jsonb_build_object(
      'captured_at', to_char(now() at time zone 'Asia/Seoul', 'YYYY-MM-DD"T"HH24:MI:SS') || '+09:00',
      'day_kst', v_today,
      'source', 'YouTube Data API v3 · 수동 새로고침',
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
            'YouTube Data API v3 · 수동 새로고침', v_note, v_payload)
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
$function$;
