-- ============================================================================
-- 🗓️ [W1] 주간 시간표 스케줄 레지스트리 + 서버 루틴 러너 체크인 — 2026-12-18 19:00
-- 작성: 루다 (handoff 📦-피클-서버-업무-루틴-1순위-7종-이관-검수)
-- 근거: notes/rogi-weekly-schedule-spec-2026-12-17.md · lab-messenger/sql/draft_w1_weekly_schedule.sql
-- 대표님 지시(2026-12-18):
--   ① 피클→서버 업무 루틴 1순위 7종을 공통 루틴 러너 1개 + 루틴별 핸들러로 빠르게 이관 (모아 #6967b24e·마크 #0b552d1c 합의)
--   ② 직원(워커)이 스케줄표를 직접 읽고('내 시간대 할 일 확인') 시작 시 진행(🟡 running) · 완료(🟢 done) · 실패(🔴 failed)를 직접 체크
--   ③ 스케줄표에 적힌 건은 그날 무조건 해결해야 하는 주업무 → 실패·누락 시 자동 재시도 + 메신저 경고 + 대기열 복구로 당일 🟢
--   ④ 전체 업무 흐름도: 스케줄표 읽기 → 실행 → 자체 완료/누락 체크 → 당일 필수 완결 → W1·영상 제작 자동화 연결
--
-- 이 파일은 W1 초안(draft)을 ★그대로 적용★ 하되 이관에 필요한 최소 확장만 더한다:
--   · schedule_runs.status 에 'running'(시작=🟡 진행) · 'retry'(실패 후 재시도 대기) 추가
--   · schedule_runs.tries(시도 횟수) · next_retry_at(다음 재시도 시각) · updated_at 추가
--   · 신설 슬롯 2개: dash-0900(09:00 대시보드) · scout-1430(화목토 14:30 유튜브 노하우 자동 탐사)
--   · 서버 러너가 맡는 11개 슬롯에 detail.runner='server' · detail.handler=<핸들러명> 부착
--   · 아직 서버 러너(writer)가 없는 슬롯은 judged=false — 빨간불 오탐 방지(스펙 3.3)
-- ============================================================================

-- 1) 계획(템플릿) -------------------------------------------------------------
create table if not exists public.schedule_plan (
  id          uuid primary key default gen_random_uuid(),
  slot_key    text not null unique,
  kind        text not null default 'slot',      -- slot | rest | publish | always
  layer       text not null default 'work',      -- work | life
  weekdays    smallint[] not null default '{1,2,3,4,5,6,7}',  -- 1=월 … 7=일
  start_min   smallint,                          -- KST 자정 기준 분 (상시는 null)
  end_min     smallint,
  title       text not null,
  detail      jsonb not null default '{}'::jsonb,
  category    text not null default '',
  assignee    text not null default '',
  action_name text not null default '',
  grace_min   smallint not null default 90,
  judged      boolean not null default true,
  sort_order  smallint not null default 0,
  enabled     boolean not null default true,
  updated_at  timestamptz not null default now()
);

comment on table public.schedule_plan is
  '주간 시간표의 계획(월~일 × 시간대). 화면은 weekdays 로 그날 행을 만들고 schedule_runs 와 붙여 실행 여부를 판정한다. detail.runner=server 인 슬롯은 집 서버 공통 루틴 러너(worker/mw_routines.py)가 읽어 실행·체크한다.';

alter table public.schedule_plan enable row level security;

drop policy if exists schedule_plan_representative_read on public.schedule_plan;
create policy schedule_plan_representative_read on public.schedule_plan
  for select to authenticated using (public.is_representative());

revoke all on public.schedule_plan from anon, authenticated;
grant select on public.schedule_plan to authenticated;
grant select, insert, update, delete on public.schedule_plan to service_role;

-- 2) 실행 기록(하루 단위) ----------------------------------------------------
create table if not exists public.schedule_runs (
  id           uuid primary key default gen_random_uuid(),
  slot_key     text not null references public.schedule_plan (slot_key) on update cascade on delete cascade,
  run_date     date not null default ((now() at time zone 'Asia/Seoul')::date),
  attempt      smallint not null default 1,
  status       text not null check (status in ('running','retry','done','partial','skipped','failed')),
  started_at   timestamptz,
  finished_at  timestamptz,
  note         text not null default '',
  link_url     text not null default '',
  evidence     jsonb not null default '{}'::jsonb,
  source       text not null default 'manual' check (source in ('scheduled_action','cron','manual')),
  tries        smallint not null default 0,     -- 실행 시도 횟수(재시도 포함)
  next_retry_at timestamptz,                    -- status='retry' 일 때 다음 재시도 시각
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  unique (slot_key, run_date, attempt)
);

comment on table public.schedule_runs is
  '슬롯별 하루 실행 기록. 러너가 시작 시 running(🟡), 성공 시 done(🟢), 실패 시 retry→(3회 소진 시) failed(🔴)로 직접 체크한다. push_schedule_run() 으로 upsert(멱등)하고, 대표가 화면에서 수동으로 완료/건너뜀을 남길 수 있다.';

create index if not exists schedule_runs_date_idx on public.schedule_runs (run_date desc);
create index if not exists schedule_runs_slot_idx on public.schedule_runs (slot_key, run_date desc);

alter table public.schedule_runs enable row level security;

drop policy if exists schedule_runs_representative_read on public.schedule_runs;
create policy schedule_runs_representative_read on public.schedule_runs
  for select to authenticated using (public.is_representative());

drop policy if exists schedule_runs_representative_write on public.schedule_runs;
create policy schedule_runs_representative_write on public.schedule_runs
  for insert to authenticated with check (public.is_representative());
drop policy if exists schedule_runs_representative_update on public.schedule_runs;
create policy schedule_runs_representative_update on public.schedule_runs
  for update to authenticated using (public.is_representative()) with check (public.is_representative());
drop policy if exists schedule_runs_representative_delete on public.schedule_runs;
create policy schedule_runs_representative_delete on public.schedule_runs
  for delete to authenticated using (public.is_representative());

revoke all on public.schedule_runs from anon, authenticated;
grant select, insert, update, delete on public.schedule_runs to authenticated;
grant select, insert, update, delete on public.schedule_runs to service_role;

-- 3) 주간 판정 RPC -----------------------------------------------------------
-- 상태 판정(서버 시각):
--   run status done/partial → done(🟢) · running/retry → pending(🟡 진행·재시도) · failed → failed(🔴) · skipped → rest
--   기록 없음: 시작 전 planned · 시작 후 end+grace 이내 pending · 지나면 missed(judged=true 슬롯만)
drop function if exists public.get_schedule_week(date);
create function public.get_schedule_week(p_week_start date)
returns table (
  slot_key text,
  kind text,
  layer text,
  weekday smallint,
  run_date date,
  start_min smallint,
  end_min smallint,
  title text,
  category text,
  assignee text,
  judged boolean,
  state text,
  run_started_at timestamptz,
  run_finished_at timestamptz,
  run_note text,
  run_link text,
  run_source text,
  run_status text,
  run_tries smallint,
  run_retry_at timestamptz
)
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_now timestamptz := now();
  v_today date := (now() at time zone 'Asia/Seoul')::date;
  v_week_start date := p_week_start - ((extract(isodow from p_week_start)::int) - 1);
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;

  return query
  with days as (
    select (d)::date as run_date,
           extract(isodow from d)::smallint as weekday
    from generate_series(v_week_start, v_week_start + 6, interval '1 day') as d
  ),
  last_run as (
    select r.slot_key, max(coalesce(r.finished_at, r.started_at, r.created_at)) as last_fin
    from public.schedule_runs as r
    where r.status in ('done', 'partial')
    group by r.slot_key
  )
  select
    p.slot_key, p.kind, p.layer, d.weekday, d.run_date,
    p.start_min, p.end_min, p.title, p.category, p.assignee, p.judged,
    case
      when r.status in ('done', 'partial') then 'done'
      when r.status in ('running', 'retry') then 'pending'
      when r.status = 'failed' then 'failed'
      when r.status = 'skipped' then 'rest'
      when p.kind = 'always' then
        case
          when lr.last_fin is null then 'planned'
          when v_now - lr.last_fin <= interval '3 hours' then 'done'
          when v_now - lr.last_fin <= interval '6 hours' then 'pending'
          else 'missed'
        end
      when p.judged is not true then 'planned'
      when v_now < ((d.run_date + make_interval(mins => p.start_min))::timestamp at time zone 'Asia/Seoul') then 'planned'
      when v_now <= ((d.run_date + make_interval(mins => p.end_min + p.grace_min))::timestamp at time zone 'Asia/Seoul') then 'pending'
      else 'missed'
    end as state,
    r.started_at, r.finished_at, r.note, r.link_url, r.source,
    r.status, r.tries, r.next_retry_at
  from public.schedule_plan as p
  join days as d on d.weekday = any (p.weekdays)
  left join public.schedule_runs as r
         on r.slot_key = p.slot_key and r.run_date = d.run_date and r.attempt = 1
  left join last_run as lr on lr.slot_key = p.slot_key
  where p.enabled
    and (p.kind <> 'always' or d.run_date = v_today)
  order by p.sort_order, d.run_date;
end;
$$;

revoke all on function public.get_schedule_week(date) from public, anon;
grant execute on function public.get_schedule_week(date) to authenticated;

-- 4) 실행 기록 푸시(토큰) — push_traffic_snapshot() 과 같은 방식 ---------------
-- 'running' 을 허용해 시작 체크(🟡)도 이 RPC 로 남길 수 있다(시도 횟수 tries 증가).
drop function if exists public.push_schedule_run(text, text, date, text, timestamptz, timestamptz, text, text, jsonb);
create function public.push_schedule_run(
  p_token_hash text,
  p_slot_key text,
  p_run_date date,
  p_status text,
  p_started_at timestamptz default null,
  p_finished_at timestamptz default null,
  p_note text default '',
  p_link text default '',
  p_evidence jsonb default '{}'::jsonb
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_expected text;
  v_id uuid;
  v_date date := coalesce(p_run_date, (now() at time zone 'Asia/Seoul')::date);
begin
  select s.iot_push_token_sha256 into v_expected
  from app_private.settings as s
  where s.singleton = true;

  if v_expected is null or v_expected = '' then
    raise exception '실행 기록 푸시가 아직 설정되지 않았습니다' using errcode = '42501';
  end if;
  if p_token_hash is null or p_token_hash <> v_expected then
    raise exception '푸시 토큰이 올바르지 않습니다' using errcode = '42501';
  end if;
  if p_status not in ('running', 'done', 'partial', 'skipped', 'failed') then
    raise exception 'status 는 running/done/partial/skipped/failed 중 하나여야 합니다' using errcode = '22023';
  end if;
  if not exists (select 1 from public.schedule_plan as pl where pl.slot_key = p_slot_key) then
    raise exception '알 수 없는 슬롯입니다: %', p_slot_key using errcode = '22023';
  end if;

  insert into public.schedule_runs as sr
    (slot_key, run_date, attempt, status, started_at, finished_at, note, link_url, evidence, source, tries, updated_at)
  values
    (p_slot_key, v_date, 1, p_status, p_started_at,
     case when p_status = 'running' then null else coalesce(p_finished_at, now()) end,
     coalesce(p_note, ''), coalesce(p_link, ''), coalesce(p_evidence, '{}'::jsonb), 'cron',
     case when p_status = 'running' then 1 else 0 end, now())
  on conflict (slot_key, run_date, attempt) do update
    set status = excluded.status,
        started_at = coalesce(excluded.started_at, sr.started_at),
        finished_at = excluded.finished_at,
        note = excluded.note,
        link_url = excluded.link_url,
        evidence = coalesce(sr.evidence, '{}'::jsonb) || excluded.evidence,
        source = excluded.source,
        tries = case when excluded.status = 'running' then sr.tries + 1 else sr.tries end,
        next_retry_at = null,
        updated_at = now()
  returning sr.id into v_id;

  return v_id;
end;
$$;

revoke all on function public.push_schedule_run(text, text, date, text, timestamptz, timestamptz, text, text, jsonb) from public;
grant execute on function public.push_schedule_run(text, text, date, text, timestamptz, timestamptz, text, text, jsonb) to anon, authenticated;

-- 5) 시드 — 업무 레이어 ------------------------------------------------------
insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category, assignee, action_name, grace_min, judged, sort_order)
values
  ('night-shop-0100', 'slot', 'work', '{1,2,3,4,5,6,7}', 60, 180,
   '쇼핑 2채널 사전제작 (쉼표의자리 2 + 쉼표 직구템 2, 최대 4편)',
   '{"note":"04:00 토큰 리셋 전까지 제작·예약"}'::jsonb,
   '제작', '루다', '🎬-새벽-쉼표-2편-사전제작-예약', 30, true, 10),

  ('night-nonshop-0300', 'slot', 'work', '{1,2,3,4,5,6,7}', 180, 240,
   '비쇼핑 사전제작 (눈깜빡 매일 · 벡터 월목 · 등대 화금)',
   '{"mon":["눈깜빡","벡터"],"tue":["눈깜빡","등대"],"wed":["눈깜빡"],"thu":["눈깜빡","벡터"],"fri":["눈깜빡","등대"],"sat":["눈깜빡"],"sun":["눈깜빡"],"note":"수·토·일은 여유 45분"}'::jsonb,
   '제작', '루다', '🎬-야간-비쇼핑-채널-사전제작', 30, true, 20),

  ('night-ledger-0400', 'slot', 'work', '{1,2,3,4,5,6,7}', 240, 300,
   '새벽 영상 정리 · D+3 관리대장 · 퇴출',
   '{"note":"300회·D+3 기준, 무음"}'::jsonb,
   '정리', '루다', '🧹-새벽-영상-정리-기록', 90, true, 30),

  ('dawn-grok-0500', 'slot', 'work', '{1,3,5,7}', 300, 420,
   '그록 해외 AI·X 트렌드', '{}'::jsonb,
   '브리핑', '루다', '🔍-그록-주간-해외-ai-x-트렌드-조사', 90, true, 40),

  ('dawn-longform-rest-0500', 'rest', 'work', '{2,4,6}', 300, 420,
   '롱폼 공실 (여유 2시간)', '{"note":"화·목·토 비어 있음"}'::jsonb,
   '여유', '—', '', 0, false, 41),

  ('rest-0700', 'rest', 'work', '{1,2,3,4,5,6,7}', 420, 540,
   'Lab 공실 (08:30 공개)', '{}'::jsonb,
   '여유', '—', '', 0, false, 45),

  ('publish-0830', 'publish', 'work', '{1,2,3,4,5,6,7}', 510, 510,
   '눈깜빡 공개', '{}'::jsonb, '공개', '—', '', 0, false, 50),
  ('publish-0930', 'publish', 'work', '{1,2,3,4,5,6,7}', 570, 570,
   '쉼표의자리 1호 공개', '{}'::jsonb, '공개', '—', '', 0, false, 51),
  ('publish-1200', 'publish', 'work', '{1,2,3,4,5,6,7}', 720, 720,
   '쉼표 직구템 1호 공개', '{}'::jsonb, '공개', '—', '', 0, false, 52),
  ('publish-1500', 'publish', 'work', '{1,4}', 900, 900,
   '벡터 라이더 랩 공개', '{}'::jsonb, '공개', '—', '', 0, false, 53),
  ('publish-2130', 'publish', 'work', '{1,2,3,4,5,6,7}', 1290, 1290,
   '쉼표의자리 2호 공개', '{}'::jsonb, '공개', '—', '', 0, false, 54),
  ('publish-2330', 'publish', 'work', '{1,2,3,4,5,6,7}', 1410, 1410,
   '쉼표 직구템 2호 공개', '{}'::jsonb, '공개', '—', '', 0, false, 55),

  ('morning-brief-0900', 'slot', 'work', '{1,2,3,4,5,6,7}', 540, 555,
   'Lab Studio 업무 브리핑', '{}'::jsonb,
   '브리핑', '루다', '🏢-lab-studio-일일-업무-브리핑', 90, true, 60),

  ('news-0915', 'slot', 'work', '{1,2,3,4,5,6,7}', 555, 600,
   '뉴스 이슈 1차 (등대지기·벡터)', '{"note":"이슈 없으면 무음"}'::jsonb,
   '뉴스', '루다', '📰-등대지기·벡터-뉴스-이슈-3회-체크', 90, true, 61),

  ('promo-1000', 'slot', 'work', '{1,2,3,4,5,6,7}', 600, 630,
   '홍보팀 SNS·커뮤니티 1차 (+3분 팟캐스트)', '{"note":"일상 7 : 광고 3"}'::jsonb,
   '홍보', '루다', '📣-홍보팀-일일-sns-커뮤니티-홍보', 90, true, 62),

  ('rest-1030', 'rest', 'work', '{1,2,3,4,5,6,7}', 630, 780,
   '여유 2.5시간', '{}'::jsonb, '여유', '—', '', 0, false, 70),

  ('news-1300', 'slot', 'work', '{1,2,3,4,5,6,7}', 780, 810,
   '뉴스 이슈 2차', '{}'::jsonb,
   '뉴스', '루다', '📰-등대지기·벡터-뉴스-이슈-3회-체크', 90, true, 80),

  ('dash-1400', 'slot', 'work', '{1,2,3,4,5,6,7}', 840, 870,
   '관제실 대시보드 갱신', '{}'::jsonb,
   '대시보드', '루다', '🔄-사무실-대시보드-자료-갱신', 90, true, 81),

  ('rest-1430', 'rest', 'work', '{1,2,3,4,5,6,7}', 870, 960,
   '여유 1.5시간', '{}'::jsonb, '여유', '—', '', 0, false, 85),

  ('promo-1600', 'slot', 'work', '{1,2,3,4,5,6,7}', 960, 990,
   '홍보팀 SNS·커뮤니티 2차', '{}'::jsonb,
   '홍보', '루다', '📣-홍보팀-일일-sns-커뮤니티-홍보', 90, true, 90),

  ('rest-1630', 'rest', 'work', '{1,2,3,4,5,6,7}', 990, 1170,
   '여유 3시간', '{}'::jsonb, '여유', '—', '', 0, false, 95),

  ('traffic-1930', 'slot', 'work', '{1,2,3,4,5,6,7}', 1170, 1200,
   '트래픽 개선안 조사·검수', '{}'::jsonb,
   '트래픽', '루다', '📈-일일-트래픽-개선안-조사', 90, true, 100),

  ('dash-2000', 'slot', 'work', '{1,2,3,4,5,6,7}', 1200, 1215,
   '관제실 대시보드 갱신', '{}'::jsonb,
   '대시보드', '루다', '🔄-사무실-대시보드-자료-갱신', 90, true, 101),

  ('news-2015', 'slot', 'work', '{1,2,3,4,5,6,7}', 1215, 1245,
   '뉴스 이슈 3차', '{}'::jsonb,
   '뉴스', '루다', '📰-등대지기·벡터-뉴스-이슈-3회-체크', 90, true, 102),

  ('partner-2045', 'slot', 'work', '{1,2,3,4,5,6,7}', 1245, 1255,
   '제휴 상품수 동기화', '{}'::jsonb,
   '제휴', '루다', '🛒-제휴-상품수-일일-동기화', 90, true, 103),

  ('report-2055', 'slot', 'work', '{1,2,3,4,5,6,7}', 1255, 1275,
   '트래픽 보고서 (차트·채널 운영 평가)', '{}'::jsonb,
   '트래픽', '루다', '📊-트래픽-보고서-준비', 90, true, 104),

  ('rest-2100', 'rest', 'work', '{1,2,3,4,5,6,7}', 1275, 1439,
   '여유 4시간 (21:15~01:00)', '{}'::jsonb, '여유', '—', '', 0, false, 110),

  ('always-messenger-5m', 'always', 'work', '{1,2,3,4,5,6,7}', null, null,
   '사내 메신저 지시 감시 (5분)', '{"every_min":5}'::jsonb,
   '상시', '루다', '💬-사내-메신저-지시-수신-감시', 0, true, 200),

  ('always-notion-10m', 'always', 'work', '{1,2,3,4,5,6,7}', null, null,
   '노션 의뢰건 감시 (10분)', '{"every_min":10}'::jsonb,
   '상시', '루다', '🔍-노션-의뢰건-10분-감시', 0, true, 201)
on conflict (slot_key) do update
  set kind = excluded.kind, layer = excluded.layer, weekdays = excluded.weekdays,
      start_min = excluded.start_min, end_min = excluded.end_min, title = excluded.title,
      detail = excluded.detail, category = excluded.category, assignee = excluded.assignee,
      action_name = excluded.action_name, grace_min = excluded.grace_min,
      judged = excluded.judged, sort_order = excluded.sort_order, updated_at = now();

-- 6) 시드 — 일상 레이어(기본 접힘) -------------------------------------------
insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category, assignee, action_name, grace_min, judged, sort_order)
values
  ('life-brief-0800',    'slot', 'life', '{1,2,3,4,5,6,7}', 480, 510, '아침 브리핑 (배달·일상)', '{}'::jsonb, '일상', '루다', 'my-day-preparation', 90, false, 300),
  ('life-ali-0830',      'slot', 'life', '{1,2,3,4,5,6,7}', 510, 540, '알리 출석체크', '{}'::jsonb, '일상', '루다', '🪙-알리익스프레스-매일-출석체크', 90, false, 301),
  ('life-lotto-buy-0900','slot', 'life', '{4}',              540, 570, '로또 5게임 구매', '{}'::jsonb, '일상', '루다', '🍀-목요일-로또-5게임-번호-추천', 90, false, 302),
  ('life-income-1000',   'slot', 'life', '{1}',              600, 630, '주간 수익 아이템 검수', '{}'::jsonb, '일상', '루다', '💡-주간-수익-아이템-검수-보고', 90, false, 303),
  ('life-goyang-1000',   'slot', 'life', '{2,4,6}',          600, 630, '고양 매물 Top 5 체크', '{}'::jsonb, '일상', '루다', '🏠-고양동산고-주변-월세-시세-체크', 90, false, 304),
  ('life-lotto-dep-1000','slot', 'life', '{3}',              600, 630, '동행복권 예치금 확인', '{}'::jsonb, '일상', '루다', '🍀-수요일-동행복권-예치금-확인', 90, false, 305),
  ('life-commute-1125',  'slot', 'life', '{1,2,3,4,5,6,7}',  685, 700, '점심 출근 준비', '{}'::jsonb, '일상', '루다', '🛵-점심-출근-준비-알림', 30, false, 306),
  ('life-commute-1725',  'slot', 'life', '{1,2,3,4,5,6,7}', 1045, 1060, '저녁 출근 준비', '{}'::jsonb, '일상', '루다', '🛵-저녁-출근-준비-알림', 30, false, 307),
  ('life-cart-0430',     'slot', 'life', '{2,5}',            270, 300, '장바구니 가격 변동 체크', '{}'::jsonb, '일상', '루다', '🛒-장바구니-가격-변동-체크', 90, false, 308),
  ('always-bixby-30m',   'always', 'life', '{1,2,3,4,5,6,7}', null, null, '일정·할일 빅스비 재실 확인 (30분)', '{"every_min":30}'::jsonb, '상시', '루다', '🔔-일정·할일-빅스비-재실-확인', 0, false, 400),
  ('always-weather-30m', 'always', 'life', '{1,2,3,4,5,6,7}', null, null, '날씨 변화·출동 방송 (30분)', '{"every_min":30}'::jsonb, '상시', '루다', '🌦️-날씨-변화·출동-잔소리-방송', 0, false, 401)
on conflict (slot_key) do update
  set kind = excluded.kind, layer = excluded.layer, weekdays = excluded.weekdays,
      start_min = excluded.start_min, end_min = excluded.end_min, title = excluded.title,
      detail = excluded.detail, category = excluded.category, assignee = excluded.assignee,
      action_name = excluded.action_name, grace_min = excluded.grace_min,
      judged = excluded.judged, sort_order = excluded.sort_order, updated_at = now();


-- 5-1) 이관에 필요한 신설 슬롯 2개 ---------------------------------------------
insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category, assignee, action_name, grace_min, judged, sort_order)
values
  ('dash-0900', 'slot', 'work', '{1,2,3,4,5,6,7}', 540, 570,
   '관제실 대시보드 갱신 (09:00)',
   '{"note":"피클 🔄 사무실 대시보드 자료 갱신 09:00 몫"}'::jsonb,
   '대시보드', '루다', '🔄-사무실-대시보드-자료-갱신', 90, true, 59),
  ('scout-1430', 'slot', 'work', '{2,4,6}', 870, 930,
   '유튜브 노하우 자동 탐사 (화·목·토)',
   '{"note":"화=채널운영·영상제작 / 목=소싱·SNS제휴 / 토=AI자동화·커머스"}'::jsonb,
   '트래픽', '루다', '🔍-유튜브-노하우-자동-탐사', 90, true, 83)
on conflict (slot_key) do update
  set kind = excluded.kind, layer = excluded.layer, weekdays = excluded.weekdays,
      start_min = excluded.start_min, end_min = excluded.end_min, title = excluded.title,
      detail = excluded.detail, category = excluded.category, assignee = excluded.assignee,
      action_name = excluded.action_name, grace_min = excluded.grace_min,
      judged = excluded.judged, sort_order = excluded.sort_order, updated_at = now();

-- 5-2) 서버 공통 루틴 러너가 맡는 슬롯 — detail.runner='server' · detail.handler=<이름> --
update public.schedule_plan set detail = coalesce(detail, '{}'::jsonb) || '{"runner":"server","handler":"ledger"}'::jsonb, updated_at = now()
 where slot_key = 'night-ledger-0400';
update public.schedule_plan set detail = coalesce(detail, '{}'::jsonb) || '{"runner":"server","handler":"dashboard"}'::jsonb, updated_at = now()
 where slot_key in ('dash-0900', 'dash-1400', 'dash-2000');
update public.schedule_plan set detail = coalesce(detail, '{}'::jsonb) || '{"runner":"server","handler":"partner"}'::jsonb, updated_at = now()
 where slot_key = 'partner-2045';
update public.schedule_plan set detail = coalesce(detail, '{}'::jsonb) || '{"runner":"server","handler":"traffic_ideas"}'::jsonb, updated_at = now()
 where slot_key = 'traffic-1930';
update public.schedule_plan set detail = coalesce(detail, '{}'::jsonb) || '{"runner":"server","handler":"traffic_report"}'::jsonb, updated_at = now()
 where slot_key = 'report-2055';
update public.schedule_plan set detail = coalesce(detail, '{}'::jsonb) || '{"runner":"server","handler":"grok"}'::jsonb, updated_at = now()
 where slot_key = 'dawn-grok-0500';
update public.schedule_plan set detail = coalesce(detail, '{}'::jsonb) || '{"runner":"server","handler":"news"}'::jsonb, updated_at = now()
 where slot_key in ('news-0915', 'news-1300', 'news-2015');
update public.schedule_plan set detail = coalesce(detail, '{}'::jsonb) || '{"runner":"server","handler":"scout"}'::jsonb, updated_at = now()
 where slot_key = 'scout-1430';

-- 5-3) writer(서버 러너)가 붙은 슬롯만 judged=true — 아직 피클이 돌리는 슬롯은 빨간불 오탐 방지용 judged=false
update public.schedule_plan
   set judged = (kind = 'slot' and coalesce(detail->>'runner', '') = 'server'),
       updated_at = now()
 where kind in ('slot');

-- 확인용 --------------------------------------------------------------------
-- select count(*) filter (where layer='work') as work, count(*) filter (where layer='life') as life from public.schedule_plan;
-- select slot_key, title, detail->>'handler' as handler, judged from public.schedule_plan where detail->>'runner'='server' order by sort_order;
-- select * from public.get_schedule_week(date_trunc('week', (now() at time zone 'Asia/Seoul'))::date) where state <> 'planned' order by run_date, start_min;
