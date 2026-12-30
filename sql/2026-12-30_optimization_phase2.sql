-- ============================================================================
-- ⚡ 2단계 최적화 (2026-12-30 OPT-2) — 누락 인덱스 5종 · worker_log_digest · news_topics DB화 · ops_triage RPC
--
--   대표님 승인(2026-12-30 10:16 KST): "실측 보고서 기준으로 2단계 최적화(누락 인덱스 5종 · 반복 로그 제거 +
--   WARN/ERROR 요약표 · ops_triage 1방 RPC · news_topics DB화)를 마크·뮤즈 합의 → Fast Path로 진행해 주세요."
--   근거 보고서: reports/2026-12-30-내부-로직-검색-정리-최적화-검토.md
--
--   이 파일이 하는 일(멱등 — 두 번 실행해도 같다):
--     1) 누락 인덱스 (EXPLAIN Seq Scan 확인된 5개 표):
--          iot_commands_running_idx          — claim_mini_speaker_commands 안 2분 초과 running 마감 UPDATE
--          lab_ops_running_started_idx       — 10분 초과 running(stale) 검사
--          schedule_plan_enabled_runner_idx  — enabled 슬롯 중 detail.runner='server'(PLAN_SQL)
--          mp4_reviews_status_upload_idx     — status·upload_status·updated_at 필터/정렬
--          mp4_reviews_channel_rundate_idx   — 채널·run_date(뉴스 회차 조회)
--          schedule_runs_rundate_attempt_idx — 워커 폴 (run_date, attempt)
--     2) public.worker_log_digest — 워커 worker.log WARN/ERROR 요약(하루 수십 행 · 5분 주기 upsert)
--     3) public.news_topics — 뉴스 주제 원장(파일 news_topics.json 의 DB 사본 · GIN(tokens) · first_date)
--        + public.mp4_reviews.topic_key / url_hash 컬럼 + 부분 인덱스(뉴스 3채널 lighthouse·vector·gakkeum)
--     4) RPC 3종(읽기 전용 2 + 주제 기록 1):
--          public.ops_triage(date, text, text)          — 진단 1방: 스케줄런 · 리뷰행 · SNS로그 · 영상원장 · 뉴스주제 · 최근 오류
--          public.news_duplicate_check(text, text, text, text[], int) — 중복 확인 1방(주제키 · URL해시 · 토큰 겹침)
--          public.news_topic_record(jsonb)               — 주제 1건 upsert(첫 기록일 유지 · blocked 2회 → discarded)
--
--   적용: Supabase SQL 1회 실행(멱등). ※ FTP 배포 게이트: SQL-1 실행·컬럼 존재 확인 전에는 OPT-6 코드를 라이브하지 않는다.
--   v1.1 (2026-12-30 뮤즈 필수 보완 반영): ① 날짜 경계 KST 고정(ops_triage 기본값·news_duplicate_check·news_topic_record)
--     ② news_duplicate_check duplicate=같은 채널(또는 common) 기준 · duplicate_any 추가 ③ news_topic_record authenticated 권한 회수
--     ④ news_topics.last_date 는 파일 date(실제 마지막 기록일, 없으면 first_date) — 동기화일로 밀지 않는다
--   되돌리기:
--     drop function if exists public.ops_triage(date, text, text);
--     drop function if exists public.news_duplicate_check(text, text, text, text[], int);
--     drop function if exists public.news_topic_record(jsonb);
--     drop table if exists public.news_topics;
--     drop table if exists public.worker_log_digest;
--     alter table public.mp4_reviews drop column if exists topic_key, drop column if exists url_hash;
--     drop index if exists public.iot_commands_running_idx;
--     drop index if exists public.lab_ops_running_started_idx;
--     drop index if exists public.schedule_plan_enabled_runner_idx;
--     drop index if exists public.mp4_reviews_status_upload_idx;
--     drop index if exists public.mp4_reviews_channel_rundate_idx;
--     drop index if exists public.schedule_runs_rundate_attempt_idx;
--   실행 뒤 확인(읽기):
--     select indexname from pg_indexes where schemaname='public' and indexname in
--       ('iot_commands_running_idx','lab_ops_running_started_idx','schedule_plan_enabled_runner_idx',
--        'mp4_reviews_status_upload_idx','mp4_reviews_channel_rundate_idx','schedule_runs_rundate_attempt_idx');
--     select public.ops_triage(current_date, null, null) ? 'schedule_runs';   -- jsonb ? 연산자
--     select public.news_duplicate_check('lighthouse', '', null, array['에너지바우처'], 14);
-- ============================================================================

-- 1) 누락 인덱스 5종(6개)
create index if not exists iot_commands_running_idx
  on public.iot_commands (claimed_at) where status = 'running';
create index if not exists lab_ops_running_started_idx
  on public.lab_ops (started_at) where status = 'running';
create index if not exists schedule_plan_enabled_runner_idx
  on public.schedule_plan ((coalesce(detail->>'runner', ''))) where enabled;
create index if not exists mp4_reviews_status_upload_idx
  on public.mp4_reviews (status, upload_status, updated_at desc);
create index if not exists mp4_reviews_channel_rundate_idx
  on public.mp4_reviews (channel, run_date);
create index if not exists schedule_runs_rundate_attempt_idx
  on public.schedule_runs (run_date, attempt);

comment on index public.iot_commands_running_idx is
  'OPT-2 2026-12-30 — claim_mini_speaker_commands 안 2분 초과 running 마감 UPDATE(Seq Scan 43M tuple → Index Scan)';
comment on index public.lab_ops_running_started_idx is
  'OPT-2 2026-12-30 — lab_ops stale 검사(status=''running'' and started_at < now()-10min · 평균 352ms)';
comment on index public.schedule_plan_enabled_runner_idx is
  'OPT-2 2026-12-30 — enabled 슬롯 중 detail.runner=''server''(워커 PLAN_SQL). 보고서 초안의 detail->>category 키는 실데이터에 없어 실제 필터 키(runner)로 대체';
comment on index public.mp4_reviews_status_upload_idx is
  'OPT-2 2026-12-30 — mp4_reviews upload_status+meta 필터(status·upload_status·updated_at 정렬)';
comment on index public.mp4_reviews_channel_rundate_idx is
  'OPT-2 2026-12-30 — 뉴스·채널 회차 조회(channel + run_date)';
comment on index public.schedule_runs_rundate_attempt_idx is
  'OPT-2 2026-12-30 — 워커 schedule_runs 폴(where run_date=.. and attempt=1 · 51ms → ms)';

-- 2) 워커 WARN/ERROR 요약표
create table if not exists public.worker_log_digest (
  day        date        not null,
  level      text        not null check (level in ('WARN', 'ERROR')),
  template   text        not null,
  hits       integer     not null default 0,
  first_at   timestamptz not null default now(),
  last_at    timestamptz not null default now(),
  sample     text        not null default '',
  updated_at timestamptz not null default now(),
  primary key (day, level, template)
);
create index if not exists worker_log_digest_day_idx
  on public.worker_log_digest (day desc, level);
comment on table public.worker_log_digest is
  'OPT-2 2026-12-30 — worker.log WARN/ERROR 만 하루·정규화 템플릿(숫자·ID·hex 마스킹) 단위로 묶은 요약(워커 mw_log_digest 가 5분 주기 upsert · ops_triage recent_errors)';
alter table public.worker_log_digest enable row level security;
revoke all on table public.worker_log_digest from public, anon, authenticated;

-- 3) 뉴스 주제 원장 + mp4_reviews 키 컬럼
create table if not exists public.news_topics (
  id         bigint generated by default as identity primary key,
  channel    text        not null,
  title      text        not null,
  norm       text        not null default '',
  tokens     text[]      not null default '{}',
  topic_key  text        not null,
  url_hash   text,
  first_date date        not null,
  last_date  date        not null,
  status     text        not null default 'queued',
  strikes    integer     not null default 0,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (channel, topic_key)
);
create index if not exists news_topics_tokens_gin
  on public.news_topics using gin (tokens);
create index if not exists news_topics_first_date_idx
  on public.news_topics (first_date desc);
create index if not exists news_topics_url_hash_idx
  on public.news_topics (url_hash) where url_hash is not null;
comment on table public.news_topics is
  'OPT-2 2026-12-30 — 뉴스 주제 원장(파일 routines/news_topics.json 의 DB 사본 · 주제키=md5(정규화 제목) · first_date=첫 기록일 · 최근 7일 항목을 워커가 handle_news 때 1 SQL 로 upsert)';
alter table public.news_topics enable row level security;
revoke all on table public.news_topics from public, anon, authenticated;

alter table public.mp4_reviews add column if not exists topic_key text;
alter table public.mp4_reviews add column if not exists url_hash text;
comment on column public.mp4_reviews.topic_key is
  'OPT-2 2026-12-30 — 뉴스 3채널 topic 정규화 제목의 md5(워커 insert_review 가 기록 · mw_news_topics_db.topic_key_of)';
comment on column public.mp4_reviews.url_hash is
  'OPT-2 2026-12-30 — 뉴스 원문 URL 정규화(host(www. 제거)+path+정렬 query)의 md5(워커 insert_review 가 기록)';
create index if not exists mp4_reviews_topic_key_idx
  on public.mp4_reviews (topic_key) where channel in ('lighthouse', 'vector', 'gakkeum');
create index if not exists mp4_reviews_url_hash_idx
  on public.mp4_reviews (url_hash) where url_hash is not null;

-- 4-a) 진단 1방 RPC — 하루 진단(스케줄런·리뷰행·SNS로그·영상원장·뉴스주제·최근오류)을 1회(≈2초)로
--     ⚠ 날짜 경계는 DB 타임존과 무관하게 KST 고정 — 기본값 (now() at time zone 'Asia/Seoul')::date (2026-12-30 v1.1 뮤즈 필수 보완)
create or replace function public.ops_triage(p_date date default ((now() at time zone 'Asia/Seoul')::date),
                                             p_slot_key text default null,
                                             p_video_id text default null)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  with win as (
    select (p_date::timestamp at time zone 'Asia/Seoul') as day_start,
           ((p_date + 1)::timestamp at time zone 'Asia/Seoul') as day_end
  )
  select jsonb_build_object(
    'date', p_date,
    'schedule_runs', (select coalesce(jsonb_agg(to_jsonb(r)), '[]'::jsonb) from (
        select slot_key, status, tries, started_at, finished_at, note, source
          from public.schedule_runs
         where run_date = p_date and (p_slot_key is null or slot_key = p_slot_key)
         order by started_at desc nulls last limit 20) r),
    'mp4_reviews', (select coalesce(jsonb_agg(to_jsonb(m)), '[]'::jsonb) from (
        select id, channel, title, status, upload_status, upload_video_id, slot_key, run_date,
               meta->'news_source'->>'url' as url, meta->>'topic' as topic, topic_key, created_at
          from public.mp4_reviews
         where case
                 when p_video_id is not null then (upload_video_id = p_video_id or id::text = p_video_id)
                 when p_slot_key is not null then (slot_key = p_slot_key or run_date = p_date)
                 else run_date = p_date
               end
         order by created_at desc limit 30) m),
    'sns_logs', (select coalesce(jsonb_agg(to_jsonb(s)), '[]'::jsonb) from (
        select channel, platform, kind, status, left(topic, 80) as topic, posted_url, created_at
          from public.sns_logs, win
         where created_at >= win.day_start and created_at < win.day_end
         order by created_at desc limit 20) s),
    'video_ledger', (select coalesce(jsonb_agg(to_jsonb(v)), '[]'::jsonb) from (
        select video_id, channel, title, views, published_at, evicted_at, reason
          from public.video_ledger, win
         where published_at >= win.day_start - interval '14 days'
         order by published_at desc limit 20) v),
    'news_topics', (select coalesce(jsonb_agg(to_jsonb(n)), '[]'::jsonb) from (
        select channel, title, first_date, last_date, status, strikes, topic_key
          from public.news_topics
         where last_date >= p_date - 7
         order by last_date desc, id desc limit 20) n),
    'recent_errors', (select coalesce(jsonb_agg(to_jsonb(e)), '[]'::jsonb) from (
        select day, level, template, hits, last_at, sample
          from public.worker_log_digest
         where day >= p_date - 1 and level = 'ERROR'
         order by last_at desc limit 20) e)
  );
$$;
comment on function public.ops_triage(date, text, text) is
  'OPT-2 2026-12-30 — 원인 진단 1방(관리 API 1회 ≈2초): schedule_runs · mp4_reviews · sns_logs · video_ledger · news_topics · worker_log_digest ERROR. p_slot_key·p_video_id 로 좁힌다';
revoke all on function public.ops_triage(date, text, text) from public, anon;
grant execute on function public.ops_triage(date, text, text) to authenticated;

-- 4-b) 뉴스 중복 확인 1방 RPC — 주제키 일치 · URL 해시 일치 · 같은 채널 토큰 3개 이상 겹침(최근 p_days 일)
--     v1.1: ① 날짜 경계 KST 고정 ② duplicate = 같은 채널(또는 common) 기준 / 다른 채널 hit 만 있으면 duplicate=false · duplicate_any=true
--     (ND-1 은 같은 주제의 최대 2채널 인계를 허용한다 — 교차 채널 hit 만으로 2번째 채널을 막지 않는다. matches[] 에 채널이 있어 호출 측이 직접 판정할 수 있다)
create or replace function public.news_duplicate_check(p_channel text,
                                                        p_topic_key text,
                                                        p_url_hash text default null,
                                                        p_tokens text[] default '{}',
                                                        p_days integer default 14)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  with win as (select greatest(coalesce(p_days, 14), 1) as days),
  t_hits as (
    select 'news_topics'::text as src, t.channel, t.title, t.first_date, t.last_date, t.status, t.topic_key
      from public.news_topics t, win
     where t.first_date >= (now() at time zone 'Asia/Seoul')::date - win.days
       and ( (p_topic_key is not null and p_topic_key <> '' and t.topic_key = p_topic_key)
          or (p_url_hash is not null and p_url_hash <> '' and t.url_hash = p_url_hash)
          or (coalesce(array_length(p_tokens, 1), 0) > 0
              and (t.channel = p_channel or t.channel = 'common')
              and cardinality(array(select unnest(t.tokens) intersect select unnest(p_tokens))) >= 3) )
  ),
  m_hits as (
    select 'mp4_reviews'::text as src, r.channel, r.title, r.run_date as first_date,
           r.run_date as last_date, r.status, r.topic_key
      from public.mp4_reviews r, win
     where r.channel in ('lighthouse', 'vector', 'gakkeum')
       and r.created_at >= now() - (win.days || ' days')::interval
       and ( (p_topic_key is not null and p_topic_key <> '' and r.topic_key = p_topic_key)
          or (p_url_hash is not null and p_url_hash <> '' and r.url_hash = p_url_hash) )
  ),
  all_hits as (select * from t_hits union all select * from m_hits)
  select jsonb_build_object(
    'duplicate', exists(select 1 from all_hits where channel = p_channel or channel = 'common'),
    'duplicate_any', exists(select 1 from all_hits),
    'matches', coalesce((
      select jsonb_agg(jsonb_build_object('src', src, 'channel', channel, 'title', title,
                                          'first_date', first_date, 'status', status, 'topic_key', topic_key))
        from all_hits), '[]'::jsonb));
$$;
comment on function public.news_duplicate_check(text, text, text, text[], integer) is
  'OPT-2 2026-12-30 — 뉴스 주제 중복 1방 확인: news_topics(주제키·URL해시·같은 채널 토큰 3개↑·최근 p_days일 first_date KST) + mp4_reviews 3채널(주제키·URL해시·최근 p_days일). duplicate=같은 채널(또는 common)·duplicate_any=다른 채널 포함';
revoke all on function public.news_duplicate_check(text, text, text, text[], integer) from public, anon;
grant execute on function public.news_duplicate_check(text, text, text, text[], integer) to authenticated;

-- 4-c) 주제 1건 upsert RPC — 첫 기록일 유지 · blocked 2회 → discarded(파일 _news_record_topic 과 같은 규칙)
--     v1.1: ① 날짜 기본값 KST 고정 ② 쓰기 RPC 는 authenticated 권한 회수(관리 API 서비스 경로 전용)
--     ※ 워커 sync(OPT-7)는 news_topics.json 파일이 기준이라 status·strikes 를 파일 값으로 덮는다 —
--       이 RPC 로 DB 만 discarded 처리한 주제는 다음 뉴스 회차 sync 때 파일 값으로 되돌아올 수 있다(수동 전용).
create or replace function public.news_topic_record(p jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_channel text := nullif(trim(coalesce(p->>'channel', '')), '');
  v_title   text := left(coalesce(p->>'title', ''), 200);
  v_norm    text := left(coalesce(p->>'norm', ''), 200);
  v_tokens  text[];
  v_status  text := coalesce(nullif(p->>'status', ''), 'queued');
  v_date    date := coalesce(nullif(p->>'date', '')::date, (now() at time zone 'Asia/Seoul')::date);
  v_url     text := nullif(p->>'url_hash', '');
  v_key     text := coalesce(nullif(p->>'topic_key', ''), md5(case when v_norm <> '' then v_norm else lower(v_title) end));
  r public.news_topics;
begin
  if v_channel is null or v_title = '' then
    raise exception 'news_topic_record: channel·title 이 필요합니다';
  end if;
  v_tokens := coalesce(array(select jsonb_array_elements_text(coalesce(p->'tokens', '[]'::jsonb))), '{}'::text[]);
  insert into public.news_topics as t
    (channel, title, norm, tokens, topic_key, url_hash, first_date, last_date, status, strikes, updated_at)
  values
    (v_channel, v_title, v_norm, v_tokens, v_key, v_url, v_date, v_date, v_status,
     case when v_status = 'blocked' then 1 else 0 end, now())
  on conflict (channel, topic_key) do update set
    title      = excluded.title,
    tokens     = excluded.tokens,
    url_hash   = coalesce(excluded.url_hash, t.url_hash),
    first_date = least(t.first_date, excluded.first_date),
    last_date  = greatest(t.last_date, excluded.last_date),
    strikes    = t.strikes + case when excluded.status = 'blocked' then 1 else 0 end,
    status     = case
                   when excluded.status = 'blocked' and t.strikes + 1 >= 2 then 'discarded'
                   when excluded.status = 'blocked' then t.status
                   else excluded.status
                 end,
    updated_at = now()
  returning * into r;
  return to_jsonb(r);
end;
$$;
comment on function public.news_topic_record(jsonb) is
  'OPT-2 2026-12-30 — 뉴스 주제 1건 upsert({channel,title,norm,tokens,topic_key,url_hash,date,status,strikes}): first_date 유지 · blocked 누적 2회면 discarded · 날짜 기본값 KST · 쓰기 전용(authenticated 권한 없음) — 워커 sync 는 파일 기준으로 덮는다';
revoke all on function public.news_topic_record(jsonb) from public, anon, authenticated;
