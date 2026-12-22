-- ============================================================================
-- 🎬 [P2] MP4 검수 통과(pending) 대기 슬롯 mp4-wait-<id8> — 폐기·보류·수정요청 시 자동 해제 포함
-- 2026-12-22 18:15 · 대표님 확정 (MP4 검수 통과 시점에 schedule_plan 슬롯 자동 등록)
--
-- · worker/mw_a1_producer.insert_review → register_pending_slot 이 mp4_reviews pending 적재 시점에
--   public.schedule_plan 에 slot_key = 'mp4-wait-<review_id 앞8>', category='업로드',
--   detail = {"role":"mp4_pending","mp4_review_id":...,"channel":...} 슬롯을 만든다.
-- · 대표님이 #mp4 화면에서 폐기(discarded)·보류(hold)·수정요청(revision)을 누르면
--   mp4_review_decide → 이 함수가 같은 트랜잭션에서 dyn-pub-/dyn-promo- 와 함께 mp4-wait-<id8> 도 enabled=false 로 비운다.
-- · 나머지 안전 조건(a~e)은 2026-12-22_0900_mp4_slot_release.sql 그대로.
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

  -- f) 이 리뷰에 연동된 동적 공개·홍보 슬롯(dyn-pub-<id8> / dyn-promo-<id8>)과
  --    검수 통과 대기 슬롯(mp4-wait-<id8>) — 2026-12-22 18:15 추가
  for r in
    update public.schedule_plan p
       set enabled = false, updated_at = now()
     where p.slot_key in ('dyn-pub-' || left(v_row.id::text, 8), 'dyn-promo-' || left(v_row.id::text, 8),
                          'mp4-wait-' || left(v_row.id::text, 8))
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
