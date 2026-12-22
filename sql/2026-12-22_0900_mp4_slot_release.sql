-- ============================================================================
-- 🎬 [P2] #mp4 삭제·보류·수정요청 시 주간시간표(schedule_plan) 잔류 슬롯 자동 해제
-- 2026-12-22 · 대표님 지시(08:42 "자동 해제..") + 모아·마크 합의
--
-- · mp4_review_decide(p_id, p_status, p_comment) 가 상태를 바꾼 같은 트랜잭션에서
--   mp4_release_slots_for_review(p_id) 를 호출해 원천 슬롯(slot_key)과 연동 동적 슬롯을 enabled=false 로 비운다.
-- · 안전 조건
--   a) 이미 업로드 완료(upload_status uploaded/dry_run 또는 uploaded_at)된 영상은 건드리지 않음
--   b) 반복 슬롯(once_date is null, 예: night-nonshop-0300)은 건드리지 않음
--   c) 같은 slot_key 에 다른 비삭제 mp4_reviews 가 남아 있으면 유지
--   d) 공용 계획 슬롯(plan-*, detail.targets 합계 > 1)은 실행 기록(schedule_runs)이 끝난 경우에만 해제
--   e) 단독 슬롯(emg-* 등 once_date 있음)은 위 조건 충족 시 해제
--   f) 이 리뷰에 연동된 dyn-pub-<id8> · dyn-promo-<id8> (detail.mp4_review_id = id) 도 enabled=false
-- · worker/*.py 변경 없음(DB 함수만).
-- ============================================================================

create or replace function public.mp4_release_slots_for_review(p_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_row public.mp4_reviews;
  v_slot public.schedule_plan;
  v_other int := 0;
  v_targets int := 0;
  v_run_done boolean := false;
  v_disabled text[] := array[]::text[];
  v_skipped text := '';
  r record;
begin
  select * into v_row from public.mp4_reviews where id = p_id;
  if not found then
    return jsonb_build_object('disabled', to_jsonb(v_disabled), 'skipped', 'not_found');
  end if;

  -- a) 이미 업로드 완료(또는 검증 업로드)된 영상은 시간표를 건드리지 않는다
  if coalesce(v_row.upload_status, '') in ('uploaded', 'dry_run') or v_row.uploaded_at is not null then
    return jsonb_build_object('disabled', to_jsonb(v_disabled), 'skipped', 'uploaded');
  end if;

  -- f) 이 리뷰에 연동된 동적 공개·홍보 슬롯 (dyn-pub-<id8> / dyn-promo-<id8>)
  for r in
    update public.schedule_plan p
       set enabled = false, updated_at = now()
     where p.slot_key in ('dyn-pub-' || left(v_row.id::text, 8), 'dyn-promo-' || left(v_row.id::text, 8))
       and p.enabled
       and coalesce(p.detail->>'mp4_review_id', '') = v_row.id::text
    returning p.slot_key
  loop
    v_disabled := array_append(v_disabled, r.slot_key);
  end loop;

  -- 원천 슬롯
  if coalesce(v_row.slot_key, '') <> '' then
    select * into v_slot from public.schedule_plan where slot_key = v_row.slot_key for update;
    if not found then
      v_skipped := 'no_slot_row';
    elsif not v_slot.enabled then
      v_skipped := 'already_off';
    elsif v_slot.once_date is null then
      -- b) 반복 공용 슬롯(예: night-nonshop-0300)은 건드리지 않는다
      v_skipped := 'recurring_slot';
    else
      -- c) 같은 슬롯에 다른 비삭제 영상이 남아 있으면 유지
      select count(*) into v_other from public.mp4_reviews x
       where x.slot_key = v_row.slot_key and x.id <> v_row.id
         and coalesce(x.status, '') <> 'discarded';
      if v_other > 0 then
        v_skipped := 'other_review_in_slot';
      else
        -- d) 공용 계획 슬롯(detail.targets 합계 > 1)은 실행 기록이 이미 끝났을 때만 해제
        select coalesce(sum(greatest(1, coalesce((t->>'count')::int, 1))), 0) into v_targets
          from jsonb_array_elements(coalesce(v_slot.detail->'targets', '[]'::jsonb)) t;
        if v_targets > 1 then
          select exists(
            select 1 from public.schedule_runs sr
             where sr.slot_key = v_row.slot_key
               and sr.run_date = v_slot.once_date
               and sr.status in ('done', 'partial', 'missed', 'skipped')
          ) into v_run_done;
          if not v_run_done then
            v_skipped := 'shared_slot_running';
          end if;
        end if;
        if v_skipped = '' then
          update public.schedule_plan set enabled = false, updated_at = now()
           where slot_key = v_row.slot_key and enabled;
          v_disabled := array_append(v_disabled, v_row.slot_key);
        end if;
      end if;
    end if;
  end if;

  return jsonb_build_object('disabled', to_jsonb(v_disabled), 'skipped', v_skipped);
end;
$$;

revoke all on function public.mp4_release_slots_for_review(uuid) from public, anon, authenticated;

create or replace function public.mp4_review_decide(p_id uuid, p_status text, p_comment text default ''::text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_row public.mp4_reviews;
  v_email text;
  v_release jsonb := '{}'::jsonb;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;
  if p_status is null or p_status not in ('approved','hold','revision','pending','discarded') then
    raise exception '허용되지 않은 상태입니다: %', coalesce(p_status, '(null)') using errcode = '22023';
  end if;
  -- '수정(revision)' 은 대표 코멘트가 있어야 워커가 재제작 방향을 잡을 수 있다 ('폐기 discarded' 는 코멘트 없이 허용)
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
         followup_state = case when p_status in ('approved','revision','discarded') then '' else followup_state end
   where id = p_id
   returning * into v_row;

  if not found then
    raise exception 'mp4_reviews 행을 찾을 수 없습니다: %', p_id using errcode = 'P0002';
  end if;

  -- 삭제(discarded)·보류(hold)·수정요청(revision) → 이 영상의 시간표 슬롯 자동 해제
  if p_status in ('discarded', 'hold', 'revision') then
    begin
      v_release := public.mp4_release_slots_for_review(p_id);
    exception when others then
      v_release := jsonb_build_object('error', sqlerrm);
    end;
    update public.mp4_reviews
       set meta = coalesce(meta, '{}'::jsonb) || jsonb_build_object('slot_release', v_release)
     where id = p_id;
  end if;

  return to_jsonb(v_row) || jsonb_build_object('slot_release', v_release);
end;
$$;
