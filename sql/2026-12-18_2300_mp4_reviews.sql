-- ============================================================================
-- 🎬 [P2] MP4 검수·승인 결재 — public.mp4_reviews + mp4_review_decide RPC
-- 2026-12-18 23:00 · 루다 (handoff 🎬-영상-제작-마크-검수-대표-승인-p2-a1-개발-및-시나리오-검증)
--
-- 흐름: A1 사전제작(마크 1차 시청각 검수 pass) → mp4_reviews(pending, 대표 승인 대기)
--       → 관제실 "🎬 MP4 결재" 탭에서 대표가 승인/보류/수정(+코멘트) → mp4_review_decide
--       → revision 은 워커가 재제작·재검수 후 새 pending 행 / approved 는 업로드 게이트 통과 시만 업로드
--
-- 상태: pending(승인 대기) · approved(승인) · hold(보류) · revision(수정 요청)
-- 업로드 가능 조건: status='approved' AND file_hash 일치 AND upload_video_id 없음 (worker/mw_youtube.upload_precheck)
-- ============================================================================

create table if not exists public.mp4_reviews (
  id              uuid primary key default gen_random_uuid(),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  channel         text not null,                       -- W1 6키: gakkeum|vector|lighthouse|comma|nyunkkambbak|commafinds
  channel_name    text not null default '',
  title           text not null,
  file_path       text not null default '',            -- 서버 02_review 경로
  video_url       text not null default '',            -- Storage public URL (미리보기)
  thumb_url       text not null default '',
  duration_sec    numeric(6,2),
  size_bytes      bigint,
  file_hash       text not null default '',            -- sha256 (승인 뒤 파일 바뀜 방지)
  status          text not null default 'pending'
                  check (status in ('pending','approved','hold','revision')),
  comment         text not null default '',            -- 대표 코멘트
  reviewed_by     text not null default '',
  reviewed_at     timestamptz,
  mark_overall    text not null default '' check (mark_overall in ('','pass','fail')),
  mark_summary    text not null default '',
  mark_result     jsonb not null default '{}'::jsonb,  -- 마크 1차 시청각 검수 원문
  mark_model      text not null default '',
  slot_key        text not null default '',            -- W1 연계 슬롯
  run_date        date,
  source          text not null default '',            -- emergency | plan | manual
  revision_round  int not null default 0,
  parent_id       uuid references public.mp4_reviews (id) on delete set null,
  revision_note   text not null default '',
  followup_state  text not null default '',            -- '' | revising | revised | failed | promo_done
  upload_status   text not null default '' check (upload_status in ('','dry_run','uploaded','failed')),
  upload_video_id text not null default '',
  upload_url      text not null default '',
  uploaded_at     timestamptz,
  promo_task_id   uuid,
  promoted_at     timestamptz,
  meta            jsonb not null default '{}'::jsonb
);

comment on table public.mp4_reviews is
  'P2 최종 MP4 검수·승인 결재. A1/마크 검수를 통과한 mp4가 pending(대표 승인 대기)으로 올라오고, 대표가 승인/보류/수정 코멘트를 남긴다. approved + file_hash 일치 + 미업로드 인 건만 업로드 게이트를 통과한다.';

create index if not exists mp4_reviews_created_idx on public.mp4_reviews (created_at desc);
create index if not exists mp4_reviews_status_idx on public.mp4_reviews (status);
create index if not exists mp4_reviews_parent_idx on public.mp4_reviews (parent_id);

alter table public.mp4_reviews enable row level security;

drop policy if exists mp4_reviews_representative_read on public.mp4_reviews;
create policy mp4_reviews_representative_read on public.mp4_reviews
  for select to authenticated using (public.is_representative());

drop policy if exists mp4_reviews_representative_write on public.mp4_reviews;
create policy mp4_reviews_representative_write on public.mp4_reviews
  for insert to authenticated with check (public.is_representative());

drop policy if exists mp4_reviews_representative_update on public.mp4_reviews;
create policy mp4_reviews_representative_update on public.mp4_reviews
  for update to authenticated using (public.is_representative()) with check (public.is_representative());

drop policy if exists mp4_reviews_representative_delete on public.mp4_reviews;
create policy mp4_reviews_representative_delete on public.mp4_reviews
  for delete to authenticated using (public.is_representative());

revoke all on public.mp4_reviews from anon, authenticated;
grant select, insert, update, delete on public.mp4_reviews to authenticated;
grant all on public.mp4_reviews to service_role;

-- 대표 결재 RPC -------------------------------------------------------------
-- 승인/보류/수정/대기 상태를 바꾸고 코멘트·검토자·시각을 남긴다.
-- approved·revision 으로 바꾸면 followup_state 를 ''로 리셋 → 워커(20초 주기)가 업로드/재제작 후속을 집는다.
drop function if exists public.mp4_review_decide(uuid, text, text);
create function public.mp4_review_decide(p_id uuid, p_status text, p_comment text default '')
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_row public.mp4_reviews;
  v_email text;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;
  if p_status is null or p_status not in ('approved','hold','revision','pending') then
    raise exception '허용되지 않은 상태입니다: %', coalesce(p_status, '(null)') using errcode = '22023';
  end if;
  -- 모아 스펙 검증 반영: '수정(revision)' 은 대표 코멘트가 있어야 워커가 재제작 방향을 잡을 수 있다
  if p_status = 'revision' and btrim(coalesce(p_comment, '')) = '' then
    raise exception '수정 요청에는 코멘트가 필요합니다' using errcode = '22023';
  end if;

  v_email := coalesce(auth.jwt() ->> 'email', '대표');

  update public.mp4_reviews
     set status = p_status,
         comment = left(btrim(coalesce(p_comment, '')), 2000),
         reviewed_by = v_email,
         reviewed_at = now(),
         updated_at = now(),
         followup_state = case when p_status in ('approved','revision') then '' else followup_state end
   where id = p_id
   returning * into v_row;

  if not found then
    raise exception 'mp4_reviews 행을 찾을 수 없습니다: %', p_id using errcode = 'P0002';
  end if;

  return to_jsonb(v_row);
end;
$$;

revoke all on function public.mp4_review_decide(uuid, text, text) from public, anon;
grant execute on function public.mp4_review_decide(uuid, text, text) to authenticated;

-- Storage 버킷(미리보기용 공개 읽기, 업로드 제한) --------------------------------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('mp4-reviews', 'mp4-reviews', true, 52428800, array['video/mp4'])
on conflict (id) do update
  set public = true, file_size_limit = 52428800, allowed_mime_types = array['video/mp4'];

drop policy if exists mp4_reviews_bucket_read on storage.objects;
create policy mp4_reviews_bucket_read on storage.objects
  for select using (bucket_id = 'mp4-reviews');
drop policy if exists mp4_reviews_bucket_insert on storage.objects;
create policy mp4_reviews_bucket_insert on storage.objects
  for insert with check (bucket_id = 'mp4-reviews');
drop policy if exists mp4_reviews_bucket_update on storage.objects;
create policy mp4_reviews_bucket_update on storage.objects
  for update using (bucket_id = 'mp4-reviews');
drop policy if exists mp4_reviews_bucket_delete on storage.objects;
create policy mp4_reviews_bucket_delete on storage.objects
  for delete using (bucket_id = 'mp4-reviews');

-- W1 긴급 편성 → A1 서버 루틴 러너가 자동으로 집도록 detail 에 runner/handler 부착 ----
create or replace function public.schedule_emergency(p_date date, p_start_min smallint, p_channel text, p_channel_name text, p_topic text, p_memo text default ''::text)
returns jsonb
language plpgsql
security definer
set search_path to ''
as $function$
declare
  v_topic text := btrim(coalesce(p_topic, ''));
  v_memo text := btrim(coalesce(p_memo, ''));
  v_channel text := btrim(coalesce(p_channel, ''));
  v_channel_name text := btrim(coalesce(p_channel_name, ''));
  v_hour integer;
  v_dow smallint;
  v_end smallint;
  v_n integer := 1;
  v_key text;
  v_task uuid;
  v_link text := '';
  v_time text;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;
  if p_date is null then
    raise exception '날짜가 필요합니다' using errcode = '22023';
  end if;
  if p_start_min is null or p_start_min < 0 or p_start_min > 1380 then
    raise exception '시작 시각은 00:00~23:00 사이여야 합니다' using errcode = '22023';
  end if;
  if v_topic = '' then
    raise exception '주제 또는 뉴스 링크를 입력해 주세요' using errcode = '22023';
  end if;
  if v_channel not in ('gakkeum','vector','lighthouse','comma','nyunkkambbak','commafinds') then
    raise exception '알 수 없는 채널입니다: %', v_channel using errcode = '22023';
  end if;
  if v_channel_name = '' then
    v_channel_name := case v_channel
      when 'gakkeum' then '가끔,상추'
      when 'vector' then '벡터 라이더 랩'
      when 'lighthouse' then '등대지기'
      when 'comma' then '쉼표의자리'
      when 'nyunkkambbak' then '눈깜빡'
      when 'commafinds' then '쉼표 직구템'
    end;
  end if;

  v_hour := p_start_min / 60;
  v_dow := extract(isodow from p_date)::smallint;
  v_end := least(p_start_min + 60, 1439)::smallint;
  v_time := lpad(v_hour::text, 2, '0') || ':' || lpad((p_start_min % 60)::text, 2, '0');
  if v_topic ~* '^https?://' then
    v_link := v_topic;
  end if;

  v_key := 'emg-' || to_char(p_date, 'YYYYMMDD') || '-' || lpad(v_hour::text, 2, '0') || '00';
  while exists (select 1 from public.schedule_plan as sp where sp.slot_key = v_key) loop
    v_n := v_n + 1;
    v_key := 'emg-' || to_char(p_date, 'YYYYMMDD') || '-' || lpad(v_hour::text, 2, '0') || '00-' || v_n;
  end loop;

  insert into public.tasks (title, description, status, assignee, created_by)
  values (
    left('[긴급 영상제작] ' || v_channel_name || ' — ' || v_topic, 190),
    '■ 긴급 편성 (주간 시간표 빈 슬롯에서 등록)' || E'\n'
      || '- 일시: ' || to_char(p_date, 'YYYY-MM-DD') || ' ' || v_time || '~'
      || lpad((v_end / 60)::text, 2, '0') || ':' || lpad((v_end % 60)::text, 2, '0') || E'\n'
      || '- 채널: ' || v_channel_name || ' (' || v_channel || ')' || E'\n'
      || '- 주제/뉴스 링크: ' || v_topic || E'\n'
      || '- 한 줄 메모: ' || case when v_memo = '' then '(없음)' else v_memo end || E'\n'
      || '- 슬롯: ' || v_key,
    'pending', '루다', auth.uid()
  )
  returning id into v_task;

  insert into public.schedule_plan
    (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category, assignee,
     action_name, grace_min, judged, sort_order, enabled, once_date)
  values (
    v_key, 'slot', 'work', array[v_dow], p_start_min, v_end,
    left('[긴급] ' || v_channel_name || ' · ' || v_topic, 120),
    jsonb_build_object(
      'emergency', true,
      'date', to_char(p_date, 'YYYY-MM-DD'),
      'channel', v_channel,
      'channel_name', v_channel_name,
      'topic', v_topic,
      'link', v_link,
      'memo', v_memo,
      'task_id', v_task::text,
      'runner', 'server',
      'handler', 'produce',
      'note', case when v_memo = '' then '긴급 편성' else '긴급 편성 · ' || v_memo end
    ),
    '긴급제작', '루다', '', 90, true, (1000 + v_hour)::smallint, true, p_date
  );

  return jsonb_build_object(
    'slot_key', v_key,
    'task_id', v_task::text,
    'run_date', to_char(p_date, 'YYYY-MM-DD'),
    'start_min', p_start_min,
    'end_min', v_end,
    'channel', v_channel,
    'channel_name', v_channel_name
  );
end;
$function$;
