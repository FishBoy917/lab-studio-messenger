-- ============================================================================
-- 🎬 [P2] MP4 검수·승인 결재 — 폐기(discarded) 상태 추가
-- 2026-12-19 17:00 · 대표님 승인 + 모아·마크 합의
--
-- 기능: mp4_review_decide RPC에 'discarded' 상태 추가
-- 변경점:
--   - 상태값 체크에 'discarded' 추가
--   - 'discarded' 상태로 변경 시 followup_state 리셋
-- ============================================================================

create or replace function public.mp4_review_decide(p_id uuid, p_status text, p_comment text default '')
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
  if p_status is null or p_status not in ('approved','hold','revision','pending','discarded') then
    raise exception '허용되지 않은 상태입니다: %', coalesce(p_status, '(null)') using errcode = '22023';
  end if;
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

  return to_jsonb(v_row);
end;
$$;

revoke all on function public.mp4_review_decide(uuid, text, text) from public, anon;
grant execute on function public.mp4_review_decide(uuid, text, text) to authenticated;
