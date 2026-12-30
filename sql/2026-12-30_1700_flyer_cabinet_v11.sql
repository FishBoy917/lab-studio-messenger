-- ============================================================================
-- 📌 전단지 캐비넷 + 자동화 4종 v1.1 — SQL-1 (2026-12-30 · 대표님 15:06 확정)
--
--   설계: reports/2026-12-30-전단지-캐비넷-자동화4종-설계서-v1.1.md §6-2 · §9
--   이 파일이 하는 일(멱등 — 두 번 실행해도 같다):
--     1) flyer_items 컬럼 2개 — deliver_channel(text · 배정 채널) · assigned_on(date · 배정일)
--        + CHECK(deliver_channel 6값) + 인덱스(deliver_channel, assigned_on)
--     2) flyer_items.account CHECK 확장 — 'commafinds' → in ('commafinds','comma')  (Threads A/B 계정 일반화)
--     3) sns_logs.platform CHECK 확장 — + 'tistory' · 'pinterest' · 'naver'  (2차 채널 기록용)
--     4) flyer_ad_claim 교체(v1.1) —
--        · 계정별 advisory lock  hashtext('sns_ad_slot:' || v_row.account)
--        · lease key = v_row.account (이미 계정별)
--        · 7:3 최근 10건 = status = 'posted' 만(draft·pending·approved 제외 — 순서 역전 방지) ·
--          kind in ('daily','ad') · channel in 계정 채널 묶음(comma → comma·gakkeum · 그 외 → 자기 채널)
--        · 하루 상한 계정당 2건 (종전 1건) → queue_reason 'daily_cap'
--        · 응답에 account 추가
--     5) flyer_ad_record 교체(v1.1) — 잠금 키 계정별 · sns_logs.channel = v_row.account(하드코딩 'commafinds' 제거) ·
--        lease 삭제 key = v_row.account (나머지 claim_token fencing·빈 posted_url 차단 그대로)
--     6) schedule_plan 1슬롯 — flyer-cleanup-0420 (04:20 · handler flyer_cleanup · 첫 1주 dry-run) · category '제휴'
--
--   되돌리기(기존 표 무영향 · 멱등):
--     delete from public.schedule_plan where slot_key = 'flyer-cleanup-0420';
--     alter table public.flyer_items drop constraint if exists flyer_items_deliver_channel_check;
--     drop index if exists public.flyer_items_deliver_idx;
--     alter table public.flyer_items drop column if exists deliver_channel, drop column if exists assigned_on;
--     -- CHECK 2종·RPC 2종은 직전 정의(sql/2026-12-30_1030_flyer_items.sql · 2026-12-30_1200_flyer_schedule.sql)로 재적용.
--   실행 뒤 확인(읽기):
--     select column_name from information_schema.columns where table_name='flyer_items'
--       and column_name in ('deliver_channel','assigned_on');
--     select conname, pg_get_constraintdef(oid) from pg_constraint where conname in
--       ('flyer_items_account_check','flyer_items_deliver_channel_check','sns_logs_platform_check');
--     select slot_key, start_min, category, detail->>'handler' as handler from public.schedule_plan
--       where slot_key = 'flyer-cleanup-0420';
-- ============================================================================

-- ---------------------------------------------------------------- 1) flyer_items 컬럼 2개 + CHECK + 인덱스
alter table public.flyer_items add column if not exists deliver_channel text not null default '';
alter table public.flyer_items add column if not exists assigned_on date;
comment on column public.flyer_items.deliver_channel is '배정 채널 — threads_a(@alzzajikgu) · threads_b(@comma.seat) · pinterest · tistory · naver · 빈 값=미배정 (2026-12-30 v1.1)';
comment on column public.flyer_items.assigned_on is '배정일(KST) — flyer_plan 이 하루 1회 배정 · 지난 assigned_on 미게시 행은 다음 날 재배정/폐기 (2026-12-30 v1.1)';

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'flyer_items_deliver_channel_check') then
    alter table public.flyer_items add constraint flyer_items_deliver_channel_check
      check (deliver_channel in ('', 'threads_a', 'threads_b', 'pinterest', 'tistory', 'naver'));
  end if;
end $$;

create index if not exists flyer_items_deliver_idx on public.flyer_items (deliver_channel, assigned_on);

-- ---------------------------------------------------------------- 2) account CHECK 확장 — Threads A/B
alter table public.flyer_items drop constraint if exists flyer_items_account_check;
alter table public.flyer_items add constraint flyer_items_account_check
  check (account in ('commafinds', 'comma'));

-- ---------------------------------------------------------------- 3) sns_logs.platform CHECK 확장 (2차 채널 기록용)
alter table public.sns_logs drop constraint if exists sns_logs_platform_check;
alter table public.sns_logs add constraint sns_logs_platform_check
  check (platform in ('threads', 'instagram', 'youtube', 'tistory', 'pinterest', 'naver'));

-- ---------------------------------------------------------------- 4) flyer_ad_claim v1.1 — 계정 일반화 · posted 기준 · 계정당 2건
create or replace function public.flyer_ad_claim(p_flyer_id uuid, p_claimed_by text default 'worker')
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_row public.flyer_items%rowtype;
  v_slot public.flyer_ad_slot%rowtype;
  v_channels text[];
  v_recent_ad integer := 0;
  v_recent_total integer := 0;
  v_today_ad integer := 0;
  v_reason text := '';
  v_token uuid;
begin
  select * into v_row from public.flyer_items where id = p_flyer_id for update;
  if not found then
    return jsonb_build_object('ok', false, 'reason', 'not_found');
  end if;
  -- 2026-12-30 v1.1 — 계정별 7:3 확인·claim 직렬화(계정마다 따로 잠근다 · 같은 트랜잭션 안에서만 유효)
  perform pg_advisory_xact_lock(hashtext('sns_ad_slot:' || v_row.account));
  if v_row.status not in ('ready','queued') then
    return jsonb_build_object('ok', false, 'reason', 'not_ready', 'status', v_row.status);
  end if;
  if coalesce(v_row.posted_url,'') <> '' then
    return jsonb_build_object('ok', false, 'reason', 'already_posted');
  end if;
  -- API 호출 사이 구간 lease — 살아 있는 lease 가 있으면 게시하지 않는다(최대 15분 뒤 TTL 만료로 풀림 · 계정별 key)
  select * into v_slot from public.flyer_ad_slot where key = v_row.account for update;
  if found and v_slot.expires_at is not null and v_slot.expires_at >= now() then
    return jsonb_build_object('ok', false, 'reason', 'lease_busy', 'expires_at', v_slot.expires_at);
  end if;
  -- 계정 채널 묶음 — comma(@comma.seat) → comma·gakkeum · commafinds(@alzzajikgu) → commafinds
  v_channels := case when v_row.account = 'comma' then array['comma','gakkeum'] else array[v_row.account] end;
  -- 최근 10건(2026-12-30 v1.1 — status = 'posted' 만: draft·pending·approved 는 광고 자리를 열지 않는다 → 순서 역전 0)
  select count(*) filter (where t.kind = 'ad'), count(*)
    into v_recent_ad, v_recent_total
    from (select kind from public.sns_logs
           where status = 'posted' and kind in ('daily','ad')
             and channel = any(v_channels)
           order by created_at desc
           limit 10) t;
  -- 하루 상한 — 계정당 2건(2026-12-30 v1.1) · sns_logs 전체 source(수동 복구 포함) · 오늘(KST) posted 광고
  select count(*) into v_today_ad from public.sns_logs
   where channel = any(v_channels) and kind = 'ad' and status = 'posted'
     and (created_at at time zone 'Asia/Seoul')::date = (now() at time zone 'Asia/Seoul')::date;
  if v_recent_ad >= 3 then
    v_reason := '7_3_wait';
  elsif v_today_ad >= 2 then
    v_reason := 'daily_cap';
  end if;
  if v_reason <> '' then
    update public.flyer_items
       set status = 'queued', queue_reason = v_reason,
           queue_entered_at = coalesce(queue_entered_at, now()), updated_at = now()
     where id = p_flyer_id and status in ('ready','queued');
    return jsonb_build_object('ok', false, 'queued', true, 'queue_reason', v_reason,
                              'account', v_row.account, 'recent_ad', v_recent_ad, 'today_ad', v_today_ad);
  end if;
  v_token := gen_random_uuid();
  update public.flyer_items
     set status = 'posting', claim_token = v_token, claimed_at = now(),
         claimed_by = coalesce(nullif(p_claimed_by,''), 'worker'), queue_reason = '', updated_at = now()
   where id = p_flyer_id and status in ('ready','queued') and coalesce(posted_url,'') = '';
  if not found then
    return jsonb_build_object('ok', false, 'reason', 'claim_race');
  end if;
  insert into public.flyer_ad_slot (key, holder_token, expires_at, updated_at)
  values (v_row.account, v_token, now() + interval '15 minutes', now())
  on conflict (key) do update set holder_token = excluded.holder_token,
                                  expires_at = excluded.expires_at, updated_at = now();
  return jsonb_build_object('ok', true, 'claim_token', v_token, 'status', 'posting',
                            'account', v_row.account, 'recent_ad', v_recent_ad, 'today_ad', v_today_ad);
end;
$$;

-- ---------------------------------------------------------------- 5) flyer_ad_record v1.1 — 채널 = 행의 account · 계정별 잠금
create or replace function public.flyer_ad_record(
  p_flyer_id uuid, p_claim_token uuid, p_channel text, p_topic text, p_body text, p_first_comment text,
  p_link_url text, p_posted_url text, p_posted_media_id text, p_first_comment_ok boolean,
  p_first_comment_media_id text, p_evidence jsonb default '{}'::jsonb,
  p_posted_at timestamptz default now(), p_last_error text default '')
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_row public.flyer_items%rowtype;
  v_log uuid;
  v_hub text;
begin
  select * into v_row from public.flyer_items where id = p_flyer_id for update;
  if not found then
    return jsonb_build_object('ok', false, 'reason', 'not_found');
  end if;
  -- 2026-12-30 v1.1 — 계정별 잠금(계정마다 따로 직렬화)
  perform pg_advisory_xact_lock(hashtext('sns_ad_slot:' || v_row.account));
  -- claim_token fencing — 토큰이 다르면 다른 워커가 회수한 것 → 기록하지 않는다
  if v_row.claim_token is null or v_row.claim_token <> p_claim_token then
    return jsonb_build_object('ok', false, 'reason', 'claim_token_mismatch');
  end if;
  if coalesce(v_row.posted_url,'') <> '' then
    return jsonb_build_object('ok', false, 'reason', 'already_recorded', 'posted_url', v_row.posted_url);
  end if;
  -- 빈 posted_url 은 기록하지 않는다(하루 상한·7:3 집계에 빈 광고가 섞이지 않게)
  if p_posted_url is null or btrim(p_posted_url) = '' then
    return jsonb_build_object('ok', false, 'reason', 'missing_posted_url');
  end if;
  -- sns_logs INSERT 는 이 한 경로에서만 — 같은 posted_url 이 이미 있으면 그 행을 재사용(중복 0)
  -- 2026-12-30 v1.1 — channel = v_row.account (종전 'commafinds' 고정 → Threads B(@comma.seat) 도 기록)
  select id into v_log from public.sns_logs
   where source = 'flyer' and kind = 'ad' and posted_url = btrim(p_posted_url)
   limit 1;
  if v_log is null then
    insert into public.sns_logs (source, slot_key, channel, platform, kind, topic, body, first_comment,
                                 link_url, status, posted_url, evidence)
    values ('flyer', '', v_row.account, 'threads', 'ad',
            coalesce(p_topic,''), coalesce(p_body,''), coalesce(p_first_comment,''),
            coalesce(p_link_url,''), 'posted', btrim(p_posted_url),
            coalesce(p_evidence,'{}'::jsonb) || jsonb_build_object('content_type','flyer'))
    returning id into v_log;
  end if;
  -- 게시 성공 → partial(hub_state=pending_card) · posted 는 허브 카드 커밋 뒤에만(store.mark_posted)
  v_hub := case when coalesce(p_first_comment_ok,false) and v_row.hub_state in ('none','assets_committed')
                then 'pending_card' else v_row.hub_state end;
  update public.flyer_items
     set sns_log_id = v_log,
         posted_url = btrim(p_posted_url),
         posted_media_id = coalesce(p_posted_media_id,''),
         posted_at = coalesce(p_posted_at, now()),
         first_comment_ok = coalesce(p_first_comment_ok,false),
         first_comment_attempts = first_comment_attempts + 1,
         first_comment_media_id = coalesce(p_first_comment_media_id,''),
         first_comment_next_retry_at = case when coalesce(p_first_comment_ok,false) then null else now() + interval '5 minutes' end,
         status = 'partial',
         hub_state = v_hub,
         queue_reason = '',
         last_error = coalesce(p_last_error,''),
         updated_at = now()
   where id = p_flyer_id and claim_token = p_claim_token;
  if not found then
    return jsonb_build_object('ok', false, 'reason', 'claim_token_mismatch');
  end if;
  delete from public.flyer_ad_slot where key = v_row.account and holder_token = p_claim_token;
  return jsonb_build_object('ok', true, 'sns_log_id', v_log, 'status', 'partial', 'hub_state', v_hub,
                            'first_comment_ok', coalesce(p_first_comment_ok,false));
end;
$$;

-- ---------------------------------------------------------------- 6) schedule_plan — flyer-cleanup-0420 (04:20 · 별도 슬롯 · 첫 1주 dry-run)
insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category,
   assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates)
select 'flyer-cleanup-0420', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 260, 280,
       '전단지 자산 청소 (04:20 · 첫 1주 dry-run)',
       '{"runner":"server","handler":"flyer_cleanup","note":"전단지 자산 청소 — 첫 1주 dry-run(lab_settings flyer.cleanup 없음= dry_run) · 7일 유예 · Pinterest 배정 30일 유예 · hub-img/affiliate · STATE_DIR/flyer_journal · flyer_media 만"}'::jsonb,
       '제휴', '루다', '', 30, true, 35, true, null, '{}'
where not exists (select 1 from public.schedule_plan where slot_key = 'flyer-cleanup-0420');

-- ---------------------------------------------------------------- 확인(읽기)
-- select column_name, data_type from information_schema.columns
--  where table_name = 'flyer_items' and column_name in ('deliver_channel','assigned_on');
-- select conname, pg_get_constraintdef(oid) from pg_constraint
--  where conname in ('flyer_items_account_check','flyer_items_deliver_channel_check','sns_logs_platform_check');
-- select slot_key, start_min, end_min, category, enabled, detail->>'handler' as handler
--  from public.schedule_plan where slot_key = 'flyer-cleanup-0420';
