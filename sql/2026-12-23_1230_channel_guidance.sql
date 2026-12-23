-- 목적: D+3 퇴출 영상 뮤즈 평가에서 승인된 개선안을 '영상 1편짜리 조치'가 아니라
--       '채널별 지침'의 버전(번호·적용일·근거·활성·롤백)으로 보관한다.
-- 범위: 새 표 1개(public.channel_guidance) + 부분 유니크 인덱스(활성은 채널당 1개) + 일반 인덱스
--       + RLS(대표 읽기 전용) + 좁은 권한 + 버전/롤백 SQL 함수 2개(plpgsql · security definer · advisory lock).
-- 여러 번 실행해도 안전(if not exists / drop policy if exists / create or replace function).
-- 되돌리기(문서 주석):
--   drop function if exists public.channel_guidance_new_version(text,jsonb,jsonb,text,text);
--   drop function if exists public.channel_guidance_rollback(text,int,text);
--   drop table if exists public.channel_guidance;
-- ============================================================================
create table if not exists public.channel_guidance (
  id             uuid primary key default gen_random_uuid(),
  channel        text not null check (channel in ('comma','commafinds','vector','lighthouse','gakkeum','nyunkkambbak')),
  version        integer not null check (version >= 1),          -- 채널별 1,2,3… (버전 번호)
  items          jsonb   not null default '[]'::jsonb
                 check (jsonb_typeof(items) = 'array'),          -- 활성 지침 스냅샷 [{scope,action,why_new,evidence,video_id}] (오래된 것→신규 순)
  evidence       jsonb   not null default '{}'::jsonb,          -- 근거 {run_date,task_no,task_id,result_url,evicted[],edit_candidates[],muse_diagnosis[]}
  active         boolean not null default false,                -- 활성 여부
  applied_at     timestamptz not null default now(),            -- 적용일 (KST 표기)
  superseded_at  timestamptz,                                   -- 새 버전으로 교체된 시각
  rolled_back_at timestamptz,                                   -- 되돌린 시각
  note           text not null default '',                      -- 교체·롤백 사유
  created_by     text not null default 'muse_evict',            -- muse_evict | manual
  created_at     timestamptz not null default now(),
  unique (channel, version)
);
create unique index if not exists channel_guidance_one_active
  on public.channel_guidance (channel) where active;            -- 활성은 채널당 1개 (DB가 보장)
create index if not exists channel_guidance_channel_idx
  on public.channel_guidance (channel, version desc);

comment on table public.channel_guidance is
  '채널별 제작 지침 버전. 퇴출 영상 뮤즈 평가에서 승인된 항목만 새 버전(items=이전 활성+신규 스냅샷)으로 쌓고, 채널당 active 1개만 다음 영상 제작(주제·대본·제작회의)에 주입한다. 되돌리기는 active 토글(전 버전 활성화).';

alter table public.channel_guidance enable row level security;
drop policy if exists channel_guidance_representative_read on public.channel_guidance;
create policy channel_guidance_representative_read on public.channel_guidance
  for select to authenticated using (public.is_representative());

revoke all on public.channel_guidance from anon, authenticated;
grant select on public.channel_guidance to authenticated;
grant select, insert, update, delete on public.channel_guidance to service_role;   -- 필요한 권한만(truncate 등 제외)

-- ── 새 버전 활성화: 한 트랜잭션(함수 실행) + 채널별 advisory lock + max+1 내부 계산 ─────────
create or replace function public.channel_guidance_new_version(
  p_channel text, p_items jsonb, p_evidence jsonb,
  p_created_by text default 'muse_evict', p_note text default ''
) returns public.channel_guidance
language plpgsql security definer set search_path = public as $$
declare v_next int; v_row public.channel_guidance;
begin
  perform pg_advisory_xact_lock(hashtext('channel_guidance:' || p_channel));
  select coalesce(max(version), 0) + 1 into v_next
    from public.channel_guidance where channel = p_channel;       -- 동시 적용 2건도 직렬화
  update public.channel_guidance set active = false, superseded_at = now(),
         note = case when note = '' then '새 버전으로 교체' else note end
   where channel = p_channel and active;
  insert into public.channel_guidance (channel, version, items, evidence, active, applied_at, note, created_by)
  values (p_channel, v_next, coalesce(p_items, '[]'::jsonb), coalesce(p_evidence, '{}'::jsonb),
          true, now(), coalesce(p_note, ''), coalesce(p_created_by, 'muse_evict'))
  returning * into v_row;
  return v_row;
end $$;

-- ── 롤백: 한 트랜잭션 — 현재 활성 해제(rolled_back_at) → 대상 버전 활성화. 대상=현재 활성이면 no-op ──
create or replace function public.channel_guidance_rollback(
  p_channel text, p_to_version int, p_reason text default ''
) returns jsonb
language plpgsql security definer set search_path = public as $$
declare v_cur int; v_hit int;
begin
  perform pg_advisory_xact_lock(hashtext('channel_guidance:' || p_channel));
  select version into v_cur from public.channel_guidance where channel = p_channel and active limit 1;
  select version into v_hit from public.channel_guidance where channel = p_channel and version = p_to_version;
  if v_hit is null then
    return jsonb_build_object('ok', false, 'error', 'version_not_found', 'channel', p_channel, 'to_version', p_to_version);
  end if;
  if v_cur = p_to_version then
    return jsonb_build_object('ok', true, 'noop', true, 'active_version', v_cur);   -- 같은 행에 rolled_back_at 안 찍음
  end if;
  update public.channel_guidance set active = false, rolled_back_at = now(),
         note = coalesce(nullif(p_reason, ''), '롤백으로 비활성')
   where channel = p_channel and active;
  update public.channel_guidance set active = true, superseded_at = null, rolled_back_at = null,
         note = case when coalesce(p_reason, '') = '' then note else '롤백 복원: ' || p_reason end
   where channel = p_channel and version = p_to_version;
  return jsonb_build_object('ok', true, 'noop', false, 'from_version', v_cur, 'active_version', p_to_version);
end $$;

revoke all on function public.channel_guidance_new_version(text, jsonb, jsonb, text, text) from public, anon, authenticated;
revoke all on function public.channel_guidance_rollback(text, integer, text) from public, anon, authenticated;
grant execute on function public.channel_guidance_new_version(text, jsonb, jsonb, text, text) to service_role;
grant execute on function public.channel_guidance_rollback(text, integer, text) to service_role;
