-- ============================================================================
-- 📌 전단지 제휴 시스템 1차 — flyer_items · flyer_events · flyer_stats_daily · flyer_ad_slot + RPC 5개 (2026-12-29 FG-1)
--
--   설계: reports/2026-12-29-전단지-제휴-시스템-설계서-v1.2.md (§3-2 · §3-3 · §3-4 · §5-4 · §7 1차)
--   이 파일이 하는 일(멱등 — 두 번 실행해도 같다):
--     1) 테이블 4개 — flyer_items(전단지 1건 = 1행) · flyer_events(허브 비콘) ·
--                    flyer_stats_daily(출처별 성과 행 · 제휴사 단위 flyer_id NULL) · flyer_ad_slot(7:3 게시 lease)
--     2) 인덱스 · RLS(대표 전용 = sns_logs 와 같은 is_representative()) · CHECK 교차 제약
--     3) RPC 5개:
--        · flyer_ingest(p jsonb)              — 30일 중복 창을 pg_advisory_xact_lock(해시 두 개를 작은 값 먼저)으로 직렬화한 INSERT
--        · flyer_ad_claim(p_flyer_id, p_claimed_by) — 7:3(최근 10건 광고 < 3) + 하루 1건 상한(sns_logs 전체 source) + lease(최대 3분) → posting
--        · flyer_ad_record(...)               — sns_logs INSERT(중복 posted_url 재사용) → flyer_items 갱신(partial · first_comment_ok) → lease 삭제
--        · flyer_ad_release(p_token)          — lease 삭제(실패·예외 경로 · 워커가 죽으면 3분 TTL 로 자동 만료)
--        · record_flyer_event(p_slug, p_kind) — 허브 비콘(anon 허용 · 같은 글 24시간 hub_view 2,000 / hub_click 500 상한)
--   동시성: mw_core.DB 는 Supabase Management API /database/query 경유(무상태 · 요청마다 별 트랜잭션)라
--           세션 단위 pg_advisory_lock 은 쓸 수 없다 → 직렬화가 필요한 곳은 전부 이 파일의 RPC 안(pg_advisory_xact_lock)에서만 한다.
--   되돌리기(기존 테이블 무영향):
--     drop function if exists public.record_flyer_event(text, text);
--     drop function if exists public.flyer_ingest(jsonb);
--     drop function if exists public.flyer_ad_record(uuid, uuid, text, text, text, text, text, text, text, boolean, text, jsonb, timestamptz, text);
--     drop function if exists public.flyer_ad_claim(uuid, text);
--     drop function if exists public.flyer_ad_release(uuid);
--     drop table if exists public.flyer_events, public.flyer_stats_daily, public.flyer_ad_slot, public.flyer_items;
--   실행 뒤 확인(읽기):
--     select table_name from information_schema.tables where table_schema='public' and table_name like 'flyer%' order by 1;
--     select proname from pg_proc where pronamespace='public'::regnamespace and proname like 'flyer\_%' or proname='record_flyer_event';
-- ============================================================================

-- ---------------------------------------------------------------- 1) flyer_items — 전단지 1건 = 1행
create table if not exists public.flyer_items (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  partner text not null check (partner in ('coupang_travel','adpick','ohou','tenping')),
  mall text not null default '',
  platform text not null,
  disclosure_key text not null,
  platform_label text not null,
  title text not null,
  summary jsonb not null default '[]'::jsonb,
  body_facts jsonb not null default '[]'::jsonb,
  price integer,
  orig_price integer,
  discount_pct integer,
  price_text text not null default '',
  orig_text text not null default '',
  off_text text not null default '',
  as_of date not null,
  valid_from date,
  valid_until date,
  ongoing boolean not null default false,
  revalidate_at date,
  season_tags text[] not null default '{}',
  season_fit boolean not null default false,
  season_reason text not null default '',
  source_url text not null,
  official_media_url text not null,
  official_media_type text not null check (official_media_type in ('video','image')),
  media_source text not null check (media_source in ('official_detail_video','official_detail_gallery')),
  video_available boolean not null default false,
  video_checked_at timestamptz,
  media_sha256 text not null default '',
  tracking_url text not null,
  tracking_domain text not null check (tracking_domain in ('link.coupang.com','bitl.bz','ozip.me','poery.me')),
  hub_slug text not null unique,
  hub_active boolean not null default false,
  hub_state text not null default 'none' check (hub_state in ('none','assets_committed','pending_card','committed','pending_remove','removed')),
  hub_committed_at timestamptz,
  card_path text not null default '',
  media_path text not null default '',
  status text not null default 'draft' check (status in ('draft','ready','queued','posting','posted','partial','expired','blocked')),
  blocked_reason text not null default '',
  queue_reason text not null default '' check (queue_reason in ('','7_3_wait','daily_cap')),
  gate_report jsonb not null default '{}'::jsonb,
  row_hash text not null default '',
  policy_version text not null default '',
  dedupe_key text not null,
  account text not null default 'commafinds' check (account = 'commafinds'),
  claim_token uuid,
  claimed_at timestamptz,
  claimed_by text not null default '',
  sns_log_id uuid,
  posted_url text not null default '',
  posted_media_id text not null default '',
  posted_at timestamptz,
  first_comment_ok boolean not null default false,
  first_comment_attempts integer not null default 0,
  first_comment_media_id text not null default '',
  first_comment_next_retry_at timestamptz,
  last_error text not null default '',
  queue_entered_at timestamptz,
  raw jsonb not null default '{}'::jsonb,
  -- v1.1 교차 제약: 제휴사 ↔ 몰 ↔ platform ↔ disclosure_key ↔ 추적 도메인 (게이트 우회 입력 차단)
  constraint flyer_partner_identity_ck check (
    (partner = 'coupang_travel' and platform = 'coupang_travel' and mall = ''  and disclosure_key = 'coupang' and tracking_domain = 'link.coupang.com') or
    (partner = 'adpick'        and platform = 'adpick'        and mall in ('trip.com','myrealtrip','traveloka') and disclosure_key = 'adpick' and tracking_domain = 'bitl.bz') or
    (partner = 'ohou'          and platform = 'ohou'          and mall = ''  and disclosure_key = 'ohou'    and tracking_domain = 'ozip.me') or
    (partner = 'tenping'       and platform = 'tenping'       and mall = ''  and disclosure_key = 'tenping' and tracking_domain = 'poery.me')
  ),
  constraint flyer_validity_ck check (
    (ongoing and valid_until is null and revalidate_at is not null) or
    ((not ongoing) and valid_until is not null and valid_from is not null and valid_from <= valid_until)
  ),
  constraint flyer_media_type_ck check (
    (official_media_type = 'video' and video_available and media_source = 'official_detail_video') or
    (official_media_type = 'image' and media_source = 'official_detail_gallery')
  ),
  constraint flyer_season_tags_ck check (
    season_tags <@ array['winter','spring','summer','autumn']::text[]
  ),
  constraint flyer_discount_ck check (
    discount_pct is null or (discount_pct >= 0 and discount_pct <= 100)
  )
);
create index if not exists flyer_items_status_idx on public.flyer_items (status, valid_until);
create index if not exists flyer_items_partner_idx on public.flyer_items (partner, created_at desc);
create index if not exists flyer_items_dedupe_idx on public.flyer_items (dedupe_key, created_at desc);
create index if not exists flyer_items_hub_state_idx on public.flyer_items (hub_state);
comment on table public.flyer_items is '전단지 제휴 1건 = 1행 (2026-12-29 FG-1 · 설계서 v1.2 §3-2) — draft→ready→(queued)→posting→partial→posted / expired·blocked · 게시 전용 아님(hub_state·first_comment_ok 로 부분 실패 표현)';
comment on column public.flyer_items.status is 'draft·ready·queued·posting·posted·partial·expired·blocked — posted 는 본문+첫 댓글(sns_logs)+허브 카드 커밋(committed) 까지 모두 성공';
comment on column public.flyer_items.account is '전단지 전용 Threads 계정 — commafinds(@alzzajikgu) 하나뿐(타 계정 복붙 금지 · CHECK 로 고정 · 2026-12-29 v1.1 뮤즈 TASK-419 보완)';
comment on column public.flyer_items.hub_state is 'none → assets_committed → pending_card → committed / pending_remove → removed (실제 허브 노출과 DB 가 어긋나지 않게)';

-- ---------------------------------------------------------------- 2) flyer_events — 허브 비콘 (0원 계측 · 개인정보 0)
create table if not exists public.flyer_events (
  id bigserial primary key,
  created_at timestamptz not null default now(),
  flyer_id uuid not null references public.flyer_items(id) on delete cascade,
  event_kind text not null check (event_kind in ('hub_view','hub_click')),
  page text not null default 'hub'
);
create index if not exists flyer_events_flyer_idx on public.flyer_events (flyer_id, created_at desc);
create index if not exists flyer_events_kind_idx on public.flyer_events (event_kind, created_at desc);
comment on table public.flyer_events is '허브 비콘 — hub_view(제휴 추천 섹션 로드 · 탭당 1회) / hub_click(카드 클릭) · 쓰기는 record_flyer_event RPC 하나만(anon) · 개인정보·쿠키·IP 0';

-- ---------------------------------------------------------------- 3) flyer_stats_daily — 성과 스냅샷(출처별 행 · 제휴사 단위 flyer_id NULL)
create table if not exists public.flyer_stats_daily (
  id bigserial primary key,
  partner text not null check (partner in ('coupang_travel','adpick','ohou','tenping')),
  flyer_id uuid null references public.flyer_items(id) on delete cascade,
  stat_date date not null,
  source text not null check (source in ('threads_insights','hub_events','manual_console')),
  period_start date,
  period_end date,
  metrics jsonb not null default '{}'::jsonb,
  collected_at timestamptz not null default now(),
  constraint flyer_stats_uk unique nulls not distinct (partner, flyer_id, stat_date, source),
  constraint flyer_stats_source_ck check (
    (source in ('threads_insights','hub_events') and flyer_id is not null)
    or (source = 'manual_console' and (
          coalesce(metrics->>'cumulative','false') <> 'true'
          or (period_start is not null and period_end is not null)))
  ),
  constraint flyer_stats_period_ck check (
    period_start is null or period_end is null or period_start <= period_end
  )
);
create index if not exists flyer_stats_partner_idx on public.flyer_stats_daily (partner, stat_date desc);
create index if not exists flyer_stats_flyer_idx on public.flyer_stats_daily (flyer_id, stat_date desc);
comment on table public.flyer_stats_daily is '전단지 성과 스냅샷 — 한 행에 출처를 섞지 않는다(threads_insights 누적 · hub_events 그날 델타 · manual_console 콘솔 화면값) · flyer_id NULL = 제휴사 단위 행 · 못 받은 값은 키 없음(0 으로 적지 않는다)';
comment on column public.flyer_stats_daily.source is 'threads_insights=Threads 미디어 인사이트 lifetime · hub_events=flyer_events 그날 하루(KST) 델타 · manual_console=제휴사 콘솔 확인값(cumulative=true 면 period_start/period_end 필수)';

-- ---------------------------------------------------------------- 4) flyer_ad_slot — 7:3 게시 lease (1행 key=commafinds · 최대 3분)
create table if not exists public.flyer_ad_slot (
  key text primary key,
  holder_token uuid not null,
  expires_at timestamptz not null,
  updated_at timestamptz not null default now()
);
comment on table public.flyer_ad_slot is '7:3 광고 게시 lease — RPC 트랜잭션 안 pg_advisory_xact_lock 과 함께 확인·게시 사이 경합 차단 · expires_at 최대 3분(워커 사망 시 자동 만료) · flyer_ad_claim/record/release 가 다룬다';

-- ---------------------------------------------------------------- 5) RLS — 대표 전용(sns_logs 와 같은 is_representative()) · worker(service_role/postgres)는 우회
alter table public.flyer_items enable row level security;
alter table public.flyer_events enable row level security;
alter table public.flyer_stats_daily enable row level security;
alter table public.flyer_ad_slot enable row level security;

drop policy if exists flyer_items_representative_read on public.flyer_items;
create policy flyer_items_representative_read on public.flyer_items
  for select to authenticated using (is_representative());
drop policy if exists flyer_items_representative_write on public.flyer_items;
create policy flyer_items_representative_write on public.flyer_items
  for all to authenticated using (is_representative()) with check (is_representative());

drop policy if exists flyer_events_representative_read on public.flyer_events;
create policy flyer_events_representative_read on public.flyer_events
  for select to authenticated using (is_representative());
drop policy if exists flyer_events_representative_write on public.flyer_events;
create policy flyer_events_representative_write on public.flyer_events
  for all to authenticated using (is_representative()) with check (is_representative());

drop policy if exists flyer_stats_daily_representative_read on public.flyer_stats_daily;
create policy flyer_stats_daily_representative_read on public.flyer_stats_daily
  for select to authenticated using (is_representative());
drop policy if exists flyer_stats_daily_representative_write on public.flyer_stats_daily;
create policy flyer_stats_daily_representative_write on public.flyer_stats_daily
  for all to authenticated using (is_representative()) with check (is_representative());

drop policy if exists flyer_ad_slot_representative_read on public.flyer_ad_slot;
create policy flyer_ad_slot_representative_read on public.flyer_ad_slot
  for select to authenticated using (is_representative());

-- ---------------------------------------------------------------- 6) record_flyer_event — 허브 비콘 (anon 허용 · 상한)
create or replace function public.record_flyer_event(p_slug text, p_kind text)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  v_id uuid;
  v_cnt integer;
begin
  if p_kind is null or p_kind not in ('hub_view','hub_click') then
    return 0;
  end if;
  select id into v_id from public.flyer_items
   where hub_slug = p_slug and hub_active = true
   limit 1;
  if v_id is null then
    return 0;
  end if;
  -- 남용 상한: 같은 글 24시간 hub_view 2,000건 · hub_click 500건 초과 시 조용히 버림
  select count(*) into v_cnt from public.flyer_events
   where flyer_id = v_id and event_kind = p_kind
     and created_at > now() - interval '24 hours';
  if (p_kind = 'hub_view' and v_cnt >= 2000) or (p_kind = 'hub_click' and v_cnt >= 500) then
    return 0;
  end if;
  insert into public.flyer_events (flyer_id, event_kind) values (v_id, p_kind);
  return 1;
end;
$$;

-- ---------------------------------------------------------------- 7) flyer_ingest — 30일 중복 창 직렬화 INSERT (draft)
create or replace function public.flyer_ingest(p jsonb)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_dedupe text := btrim(coalesce(p->>'dedupe_key',''));
  v_track  text := btrim(coalesce(p->>'tracking_url',''));
  v_slug   text := btrim(coalesce(p->>'hub_slug',''));
  v_h1 bigint;
  v_h2 bigint;
  v_existing uuid;
  v_id uuid;
  v_tags text[];
begin
  if v_dedupe = '' or v_track = '' or v_slug = '' then
    return jsonb_build_object('ok', false, 'reason', 'missing_key',
                              'detail', 'dedupe_key · tracking_url · hub_slug 필수');
  end if;
  -- 30일 중복 창 직렬화: 해시 두 개를 항상 작은 값 먼저 잠근다(잠금 순서 고정 · 교착 0)
  v_h1 := hashtext('flyer:dedupe:' || v_dedupe)::bigint;
  v_h2 := hashtext('flyer:track:' || v_track)::bigint;
  if v_h1 <= v_h2 then
    perform pg_advisory_xact_lock(v_h1);
    perform pg_advisory_xact_lock(v_h2);
  else
    perform pg_advisory_xact_lock(v_h2);
    perform pg_advisory_xact_lock(v_h1);
  end if;
  select id into v_existing from public.flyer_items
   where (dedupe_key = v_dedupe or tracking_url = v_track)
     and created_at > now() - interval '30 days'
     and status not in ('blocked')
   order by created_at desc
   limit 1;
  if v_existing is not null then
    return jsonb_build_object('ok', false, 'reason', 'duplicate_30d', 'existing_id', v_existing);
  end if;
  if exists (select 1 from public.flyer_items where hub_slug = v_slug) then
    return jsonb_build_object('ok', false, 'reason', 'hub_slug_exists', 'hub_slug', v_slug);
  end if;
  v_tags := coalesce(array(select jsonb_array_elements_text(coalesce(p->'season_tags','[]'::jsonb))), '{}'::text[]);
  begin
    insert into public.flyer_items (
      partner, mall, platform, disclosure_key, platform_label, title, summary, body_facts,
      price, orig_price, discount_pct, price_text, orig_text, off_text,
      as_of, valid_from, valid_until, ongoing, revalidate_at,
      season_tags, season_fit, season_reason,
      source_url, official_media_url, official_media_type, media_source,
      video_available, video_checked_at, media_sha256,
      tracking_url, tracking_domain, hub_slug,
      status, policy_version, dedupe_key, account, raw, row_hash
    ) values (
      p->>'partner', coalesce(p->>'mall',''), p->>'platform', p->>'disclosure_key', p->>'platform_label', p->>'title',
      coalesce(p->'summary','[]'::jsonb), coalesce(p->'body_facts','[]'::jsonb),
      nullif(p->>'price','')::integer, nullif(p->>'orig_price','')::integer, nullif(p->>'discount_pct','')::integer,
      coalesce(p->>'price_text',''), coalesce(p->>'orig_text',''), coalesce(p->>'off_text',''),
      (p->>'as_of')::date, nullif(p->>'valid_from','')::date, nullif(p->>'valid_until','')::date,
      coalesce((p->>'ongoing')::boolean, false), nullif(p->>'revalidate_at','')::date,
      v_tags,
      coalesce((p->>'season_fit')::boolean, false), coalesce(p->>'season_reason',''),
      p->>'source_url', p->>'official_media_url', p->>'official_media_type', p->>'media_source',
      coalesce((p->>'video_available')::boolean, false), nullif(p->>'video_checked_at','')::timestamptz,
      coalesce(p->>'media_sha256',''),
      v_track, p->>'tracking_domain', v_slug,
      'draft', coalesce(p->>'policy_version',''), v_dedupe, 'commafinds',
      coalesce(p->'raw','{}'::jsonb), coalesce(p->>'row_hash','')
    ) returning id into v_id;
  exception when check_violation or not_null_violation or unique_violation
                 or invalid_datetime_format or invalid_text_representation or numeric_value_out_of_range then
    return jsonb_build_object('ok', false, 'reason', 'constraint_violation', 'detail', SQLERRM);
  end;
  return jsonb_build_object('ok', true, 'id', v_id, 'status', 'draft', 'hub_slug', v_slug);
end;
$$;

-- ---------------------------------------------------------------- 8) flyer_ad_claim — 7:3 + 하루 상한 + lease → posting
create or replace function public.flyer_ad_claim(p_flyer_id uuid, p_claimed_by text default 'worker')
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_row public.flyer_items%rowtype;
  v_slot public.flyer_ad_slot%rowtype;
  v_recent_ad integer := 0;
  v_recent_total integer := 0;
  v_today_ad integer := 0;
  v_reason text := '';
  v_token uuid;
begin
  -- 같은 트랜잭션 안에서만 유효한 잠금 — 7:3 확인·claim 직렬화 (세션 잠금 아님)
  perform pg_advisory_xact_lock(hashtext('sns_ad_slot:commafinds'));
  select * into v_row from public.flyer_items where id = p_flyer_id for update;
  if not found then
    return jsonb_build_object('ok', false, 'reason', 'not_found');
  end if;
  if v_row.status not in ('ready','queued') then
    return jsonb_build_object('ok', false, 'reason', 'not_ready', 'status', v_row.status);
  end if;
  if coalesce(v_row.posted_url,'') <> '' then
    return jsonb_build_object('ok', false, 'reason', 'already_posted');
  end if;
  -- API 호출 사이 구간 lease — 살아 있는 lease 가 있으면 게시하지 않는다(최대 3분 뒤 TTL 만료로 풀림)
  select * into v_slot from public.flyer_ad_slot where key = v_row.account for update;
  if found and v_slot.expires_at is not null and v_slot.expires_at >= now() then
    return jsonb_build_object('ok', false, 'reason', 'lease_busy', 'expires_at', v_slot.expires_at);
  end if;
  -- 최근 10건(draft+posted · daily+ad · 같은 Meta 계정 묶음 = commafinds/@alzzajikgu)의 광고 수 — mw_sns.recent_kind_counts 와 같은 규칙
  select count(*) filter (where t.kind = 'ad'), count(*)
    into v_recent_ad, v_recent_total
    from (select kind from public.sns_logs
           where status in ('draft','posted') and kind in ('daily','ad')
             and channel = v_row.account
           order by created_at desc
           limit 10) t;
  -- 하루 1건 상한 — sns_logs 전체 source(수동 복구 포함) · 오늘(KST) posted 광고
  select count(*) into v_today_ad from public.sns_logs
   where channel = v_row.account and kind = 'ad' and status = 'posted'
     and (created_at at time zone 'Asia/Seoul')::date = (now() at time zone 'Asia/Seoul')::date;
  if v_recent_ad >= 3 then
    v_reason := '7_3_wait';
  elsif v_today_ad >= 1 then
    v_reason := 'daily_cap';
  end if;
  if v_reason <> '' then
    update public.flyer_items
       set status = 'queued', queue_reason = v_reason,
           queue_entered_at = coalesce(queue_entered_at, now()), updated_at = now()
     where id = p_flyer_id and status in ('ready','queued');
    return jsonb_build_object('ok', false, 'queued', true, 'queue_reason', v_reason,
                              'recent_ad', v_recent_ad, 'today_ad', v_today_ad);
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
  values (v_row.account, v_token, now() + interval '3 minutes', now())
  on conflict (key) do update set holder_token = excluded.holder_token,
                                  expires_at = excluded.expires_at, updated_at = now();
  return jsonb_build_object('ok', true, 'claim_token', v_token, 'status', 'posting',
                            'account', v_row.account, 'recent_ad', v_recent_ad, 'today_ad', v_today_ad);
end;
$$;

-- ---------------------------------------------------------------- 9) flyer_ad_record — sns_logs INSERT → flyer_items 갱신(partial) → lease 삭제
create or replace function public.flyer_ad_record(
  p_flyer_id uuid,
  p_claim_token uuid,
  p_channel text,
  p_topic text,
  p_body text,
  p_first_comment text,
  p_link_url text,
  p_posted_url text,
  p_posted_media_id text,
  p_first_comment_ok boolean,
  p_first_comment_media_id text,
  p_evidence jsonb default '{}'::jsonb,
  p_posted_at timestamptz default now(),
  p_last_error text default ''
) returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  v_row public.flyer_items%rowtype;
  v_log uuid;
  v_hub text;
begin
  perform pg_advisory_xact_lock(hashtext('sns_ad_slot:commafinds'));
  select * into v_row from public.flyer_items where id = p_flyer_id for update;
  if not found then
    return jsonb_build_object('ok', false, 'reason', 'not_found');
  end if;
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
  select id into v_log from public.sns_logs
   where source = 'flyer' and kind = 'ad' and posted_url = btrim(p_posted_url)
   limit 1;
  if v_log is null then
    insert into public.sns_logs (source, slot_key, channel, platform, kind, topic, body, first_comment,
                                 link_url, status, posted_url, evidence)
    values ('flyer', '', 'commafinds', 'threads', 'ad',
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

-- ---------------------------------------------------------------- 10) flyer_ad_release — 실패·예외 경로에서도 반드시 lease 해제
create or replace function public.flyer_ad_release(p_token uuid)
returns boolean
language plpgsql
security definer
set search_path = public
as $$
declare
  v_n integer;
begin
  delete from public.flyer_ad_slot where holder_token = p_token;
  get diagnostics v_n = row_count;
  return v_n > 0;
end;
$$;

-- ---------------------------------------------------------------- 11) 실행 권한 — 비콘만 anon 허용(허용 slug·hub_active·상한 안에서만 INSERT) · 나머지는 worker(service_role)
revoke all on function public.record_flyer_event(text, text) from public;
grant execute on function public.record_flyer_event(text, text) to anon, authenticated, service_role;
revoke all on function public.flyer_ingest(jsonb) from public;
grant execute on function public.flyer_ingest(jsonb) to service_role;
revoke all on function public.flyer_ad_claim(uuid, text) from public;
grant execute on function public.flyer_ad_claim(uuid, text) to service_role;
revoke all on function public.flyer_ad_record(uuid, uuid, text, text, text, text, text, text, text, boolean, text, jsonb, timestamptz, text) from public;
grant execute on function public.flyer_ad_record(uuid, uuid, text, text, text, text, text, text, text, boolean, text, jsonb, timestamptz, text) to service_role;
revoke all on function public.flyer_ad_release(uuid) from public;
grant execute on function public.flyer_ad_release(uuid) to service_role;

-- ---------------------------------------------------------------- 12) 헬퍼 확장: is_representative() 는 기존 함수 그대로 사용 (신규 정의 없음)
