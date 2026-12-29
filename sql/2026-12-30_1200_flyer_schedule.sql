-- ============================================================================
-- 📌 전단지 제휴 시스템 3차 — flyer 스케줄 7슬롯 + 게시 백오프 컬럼 2개 + record_flyer_event 상한 동시성 (2026-12-29 FP-5)
--
--   설계: reports/2026-12-29-전단지-제휴-시스템-설계서-v1.2.md §5-5 · §8
--   이 파일이 하는 일(멱등 — 두 번 실행해도 같다):
--     1) flyer_items 컬럼 2개 추가 — publish_attempts · next_attempt_at (본문 게시 실패 백오프 5분→15분→중단 기록)
--     2) record_flyer_event 교체 — 상한(count→insert)을 pg_advisory_xact_lock 으로 같은 글·같은 kind 끼리 직렬화
--        (동시 호출에서 2,000/500 을 몇 건 넘던 경합 차단 — 1차 이월 메모)
--     2b) flyer_ad_claim 교체 — lease TTL 3분 → 15분 (2026-12-29 v1.1 · 뮤즈 TASK-429 필수 보완: 영상 대기 600초+첫 댓글 < lease)
--     3) schedule_plan 7슬롯(멱등 upsert · detail.runner='server'):
--        · flyer-expire-0010  00:10  handler flyer_expire — 만료 → expired · 허브 카드 제거 · 상시 revalidate_due
--        · flyer-daily-1030   10:30  handler flyer_daily  — draft 게이트 → 카드·자산 커밋 → (스위치 ON) 게시 → 허브 카드
--        · flyer-tick-1035 · 1200 · 1500 · 1800 · 2030  handler flyer_tick — 재시도·재개 전담(하루 5회)
--        category '제휴' — #week 주간시간표 표시 대상 아님(2026-12-28 지시: 일상·별도 스케줄은 #week 에 적지 않는다)
--   되돌리기(기존 테이블 무영향):
--     delete from public.schedule_plan where slot_key in ('flyer-expire-0010','flyer-daily-1030',
--       'flyer-tick-1035','flyer-tick-1200','flyer-tick-1500','flyer-tick-1800','flyer-tick-2030');
--     alter table public.flyer_items drop column if exists next_attempt_at;
--     alter table public.flyer_items drop column if exists publish_attempts;
--   실행 뒤 확인(읽기):
--     select slot_key, start_min, end_min, category, enabled, detail->>'handler' as handler
--       from public.schedule_plan where slot_key like 'flyer-%' order by start_min;
--     select column_name from information_schema.columns where table_name='flyer_items'
--       and column_name in ('publish_attempts','next_attempt_at');
-- ============================================================================

-- ---------------------------------------------------------------- 1) 본문 게시 실패 백오프 컬럼 2개
alter table public.flyer_items add column if not exists publish_attempts integer not null default 0;
alter table public.flyer_items add column if not exists next_attempt_at timestamptz;
comment on column public.flyer_items.publish_attempts is '본문 게시 실패 횟수 — 1회 5분 · 2회 15분 뒤 재시도 · 3회 blocked(publish_failed) (2026-12-29 FP-5)';
comment on column public.flyer_items.next_attempt_at is '다음 게시 시도 가능 시각 — 이 시각 전에는 ready 행을 게시하지 않는다(null = 바로 가능)';

-- ---------------------------------------------------------------- 2) record_flyer_event — 상한 동시성(같은 글·같은 kind 직렬화)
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
  -- 2026-12-29 FP-5: 같은 글·같은 kind 의 count→insert 를 이 트랜잭션 안에서 직렬화(동시 호출에서 상한 초과 차단)
  perform pg_advisory_xact_lock(hashtext('flyer:event:' || v_id::text || ':' || p_kind)::bigint);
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

-- ---------------------------------------------------------------- 2b) flyer_ad_claim 교체 (2026-12-29 v1.1 — 뮤즈 TASK-429 필수 보완)
--   lease TTL 3분 → 15분 — 영상 대기 최대 600초(THREADS_VIDEO_WAIT_TIMEOUT)+첫 댓글 대기·재시도를 덮는다(lease 만료 뒤 다른 광고가 끼어드는 구멍 차단). 나머지는 1차와 동일.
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
  -- API 호출 사이 구간 lease — 살아 있는 lease 가 있으면 게시하지 않는다(최대 15분 뒤 TTL 만료로 풀림 · 2026-12-29 v1.1)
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
  values (v_row.account, v_token, now() + interval '15 minutes', now())
  on conflict (key) do update set holder_token = excluded.holder_token,
                                  expires_at = excluded.expires_at, updated_at = now();
  return jsonb_build_object('ok', true, 'claim_token', v_token, 'status', 'posting',
                            'account', v_row.account, 'recent_ad', v_recent_ad, 'today_ad', v_today_ad);
end;
$$;

-- ---------------------------------------------------------------- 3) flyer 스케줄 7슬롯 (멱등 upsert)
insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category,
   assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates)
values
  ('flyer-expire-0010', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 10, 30,
   '전단지 제휴 만료 점검 (00:10 · 허브 카드 제거 포함)',
   '{"runner":"server","handler":"flyer_expire","note":"전단지 제휴 만료 — valid_until < 오늘 → expired · 허브 카드 제거 · 상시 revalidate_due"}'::jsonb,
   '제휴', '루다', '', 15, true, 3, true, null, '{}'),

  ('flyer-daily-1030', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 630, 660,
   '전단지 제휴 일일 (10:30 · 게이트→카드·자산→게시→허브 카드)',
   '{"runner":"server","handler":"flyer_daily","note":"전단지 제휴 일일 — draft 게이트 → 카드·자산 커밋 → (게시 스위치 ON) G-13 → 7:3·하루 1건 claim → Threads 게시 → 허브 카드 커밋"}'::jsonb,
   '제휴', '루다', '', 30, true, 61, true, null, '{}'),

  ('flyer-tick-1035', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 635, 650,
   '전단지 제휴 재시도·재개 (10:35)',
   '{"runner":"server","handler":"flyer_tick","note":"전단지 제휴 재시도·재개 — 저널 복구 · pending_remove/pending_card · 첫 댓글 재시도 · stale 회수 · ready 잔류 · queued 소진"}'::jsonb,
   '제휴', '루다', '', 15, true, 62, true, null, '{}'),

  ('flyer-tick-1200', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 720, 735,
   '전단지 제휴 재시도·재개 (12:00)',
   '{"runner":"server","handler":"flyer_tick","note":"전단지 제휴 재시도·재개 — 저널 복구 · pending_remove/pending_card · 첫 댓글 재시도 · stale 회수 · ready 잔류 · queued 소진"}'::jsonb,
   '제휴', '루다', '', 15, true, 78, true, null, '{}'),

  ('flyer-tick-1500', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 900, 915,
   '전단지 제휴 재시도·재개 (15:00)',
   '{"runner":"server","handler":"flyer_tick","note":"전단지 제휴 재시도·재개 — 저널 복구 · pending_remove/pending_card · 첫 댓글 재시도 · stale 회수 · ready 잔류 · queued 소진"}'::jsonb,
   '제휴', '루다', '', 15, true, 92, true, null, '{}'),

  ('flyer-tick-1800', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 1080, 1095,
   '전단지 제휴 재시도·재개 (18:00)',
   '{"runner":"server","handler":"flyer_tick","note":"전단지 제휴 재시도·재개 — 저널 복구 · pending_remove/pending_card · 첫 댓글 재시도 · stale 회수 · ready 잔류 · queued 소진"}'::jsonb,
   '제휴', '루다', '', 15, true, 100, true, null, '{}'),

  ('flyer-tick-2030', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 1230, 1245,
   '전단지 제휴 재시도·재개 (20:30)',
   '{"runner":"server","handler":"flyer_tick","note":"전단지 제휴 재시도·재개 — 저널 복구 · pending_remove/pending_card · 첫 댓글 재시도 · stale 회수 · ready 잔류 · queued 소진"}'::jsonb,
   '제휴', '루다', '', 15, true, 118, true, null, '{}')
on conflict (slot_key) do update set
  kind = excluded.kind, layer = excluded.layer, weekdays = excluded.weekdays,
  start_min = excluded.start_min, end_min = excluded.end_min, title = excluded.title,
  detail = excluded.detail, category = excluded.category, assignee = excluded.assignee,
  grace_min = excluded.grace_min, judged = excluded.judged, sort_order = excluded.sort_order,
  enabled = true, once_date = null, skip_dates = '{}', updated_at = now();
