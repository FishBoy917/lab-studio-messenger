-- 📣 SNS 게시 전 검수·대표 승인 게이트 (#9db7cc80) — 2026-12-20

-- 상태 제약 조건 확장 (pending·approved·hold 추가)
alter table public.sns_logs drop constraint if exists sns_logs_status_check;
alter table public.sns_logs add constraint sns_logs_status_check check (status in ('draft','posted','failed','blocked','skipped','expired','pending','approved','hold'));

-- 대표 결재 RPC 함수
create or replace function public.sns_review_decide(p_id uuid, p_decision text, p_comment text default '') returns jsonb
security definer
set search_path = ''
language plpgsql as $$
declare
  result jsonb;
begin
  -- 대표만 호출 가능
  if not public.is_representative() then
    raise exception using errcode = '42501', message = 'Only representative can review SNS posts';
  end if;

  -- 결정 유효성 검사
  if p_decision is null or p_decision not in ('approve', 'hold', 'reject') then
    raise exception using errcode = '22023', message = 'Invalid decision, must be approve/hold/reject';
  end if;

  -- 상태 업데이트
  update public.sns_logs
  set status = case
    when p_decision = 'approve' then 'approved'
    when p_decision = 'hold' then 'hold'
    when p_decision = 'reject' then 'skipped'
    end,
  evidence = coalesce(evidence,'{}'::jsonb) || jsonb_build_object(
    'decision', case when p_decision = 'reject' then 'skipped_rejected' else p_decision end,
    'comment', left(trim(coalesce(p_comment,'')), 1000),
    'reviewed_by', coalesce(auth.jwt()->>'email','대표'),
    'reviewed_at', now()
  )
  where id = p_id
  returning to_jsonb(public.sns_logs.*) into result;

  if not found or result is null then
    raise exception using errcode = 'P0002', message = 'SNS post not found';
  end if;

  return result;
end;
$$;

-- 권한 설정
revoke all on function public.sns_review_decide(uuid, text, text) from public, anon;
grant execute on function public.sns_review_decide(uuid, text, text) to authenticated;
