-- Lab Studio 사내 메신저 3단계 — 🏠 IoT 현황 탭 '원격 제어'(명령 큐)
-- 2026-12-14. 별도 Supabase 프로젝트(lab-messenger)에만 적용. Rider Log와 무관.
--
-- 구조
--   브라우저(대표 로그인)  --enqueue_iot_command()-->  public.iot_commands (pending)
--   GCP VM 워커           --claim_iot_commands()---->  running  → Tuya/SmartThings 실행
--                         --complete_iot_command()-->  done / failed
--                         └ iot_snapshot_push.py 1회 → iot_snapshots 갱신 → 화면 실시간 반영
--
--   * 브라우저는 테이블에 직접 INSERT 할 수 없다. 명령은 반드시 아래 RPC로만 넣는다.
--   * VM 워커는 iot_snapshots 푸시와 같은 토큰(sha256)으로 claim/complete 한다.
--   * 잠금 구멍(1-2 공유기, 3-4 로보락 충전, 3-3 접속불량)은 DB·워커·화면 세 곳에서 모두 막는다.

-- 1) 명령 큐 테이블 -----------------------------------------------------------
create table if not exists public.iot_commands (
  id uuid primary key default gen_random_uuid(),
  kind text not null,
  payload jsonb not null default '{}'::jsonb,
  status text not null default 'pending',
  result_text text,
  requested_by uuid,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  claimed_at timestamptz,
  finished_at timestamptz,
  constraint iot_commands_kind_chk
    check (kind in ('outlet', 'life_mode', 'speaker_volume', 'speaker_stop', 'device_seq')),
  constraint iot_commands_status_chk
    check (status in ('pending', 'running', 'done', 'failed'))
);

comment on table public.iot_commands is
  '대표 화면 IoT 탭에서 누른 원격 제어 1건. VM 워커(iot_command_worker.py)가 3초 주기로 집어 실행한다.';

-- 이미 만들어진 테이블이면 kind 목록만 다시 맞춘다 (2026-12-14 device_seq 추가)
alter table public.iot_commands drop constraint if exists iot_commands_kind_chk;
alter table public.iot_commands add constraint iot_commands_kind_chk
  check (kind in ('outlet', 'life_mode', 'speaker_volume', 'speaker_stop', 'device_seq'));

create index if not exists iot_commands_pending_idx
  on public.iot_commands (created_at) where status = 'pending';
create index if not exists iot_commands_recent_idx
  on public.iot_commands (created_at desc);

-- 2) 잠금 구멍 판정 -----------------------------------------------------------
--   iot_mcp_server.py 의 HARD_LOCK_OUTLETS·never_on 과 같은 내용을 DB에도 둔다(이중 방어).
create or replace function public.iot_outlet_lock_reason(p_strip text, p_code text)
returns text
language sql
immutable
set search_path = ''
as $$
  select case
    when p_strip = '1' and p_code = 'switch_2'
      then '공유기 전원(Wi-Fi) — 끊기면 집 전체 인터넷과 IoT 제어가 함께 끊깁니다'
    when p_strip = '3' and p_code = 'switch_4'
      then '로봇청소기 충전 도크 — 끊기면 청소기가 충전되지 않습니다'
    when p_strip = '3' and p_code = 'switch_3'
      then '접속불량으로 사용을 중지한 구멍입니다'
    else null
  end;
$$;

-- 3) RLS ---------------------------------------------------------------------
alter table public.iot_commands enable row level security;

drop policy if exists iot_commands_representative_read on public.iot_commands;
create policy iot_commands_representative_read on public.iot_commands
  for select to authenticated using (public.is_representative());

revoke all on public.iot_commands from anon, authenticated;
grant select on public.iot_commands to authenticated;
grant select, insert, update, delete on public.iot_commands to service_role;

-- 4) 대표 화면 → 명령 넣기 ----------------------------------------------------
create or replace function public.enqueue_iot_command(p_kind text, p_payload jsonb)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_id uuid;
  v_pending integer;
  v_strip text;
  v_code text;
  v_on boolean;
  v_mode text;
  v_target text;
  v_volume integer;
  v_lock text;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 기기를 제어할 수 있습니다' using errcode = '42501';
  end if;

  if p_payload is null or jsonb_typeof(p_payload) <> 'object' then
    raise exception 'payload는 JSON 객체여야 합니다' using errcode = '22023';
  end if;

  -- 큐가 밀린 채로 쌓이면 VM이 죽었을 가능성이 크다. 20건까지만 받는다.
  select count(*) into v_pending
  from public.iot_commands
  where status in ('pending', 'running');
  if v_pending >= 20 then
    raise exception '대기 중인 명령이 너무 많습니다(%). VM 워커 상태를 확인한 뒤 다시 시도해 주세요', v_pending
      using errcode = '54000';
  end if;

  if p_kind = 'outlet' then
    v_strip := nullif(p_payload->>'strip', '');
    v_code := nullif(p_payload->>'code', '');
    if v_strip is null or v_strip !~ '^[1-6]$' then
      raise exception '멀티탭 번호는 1~6입니다' using errcode = '22023';
    end if;
    if v_code is null or v_code !~ '^(switch_[1-5]|switch_usb1)$' then
      raise exception '구멍 코드가 올바르지 않습니다' using errcode = '22023';
    end if;
    if jsonb_typeof(p_payload->'on') is distinct from 'boolean' then
      raise exception 'on 은 true/false 여야 합니다' using errcode = '22023';
    end if;
    v_on := (p_payload->>'on')::boolean;
    v_lock := public.iot_outlet_lock_reason(v_strip, v_code);
    if v_lock is not null then
      raise exception '잠근 구멍입니다 — %', v_lock using errcode = '42501';
    end if;
  elsif p_kind = 'life_mode' then
    v_mode := nullif(p_payload->>'mode', '');
    if v_mode is null or v_mode not in
        ('home', 'away', 'sleep', 'rest', 'morning', 'rest_end', 'ventilation', 'ventilation_end') then
      raise exception '생활모드는 home·away·sleep·rest·morning·rest_end·ventilation·ventilation_end 중 하나입니다'
        using errcode = '22023';
    end if;
  elsif p_kind = 'device_seq' then
    -- 순차 제어(멀티탭 전원 + IR 리모컨 + 회전 등)는 워커가 iot_mcp_server 함수 1개로 실행한다.
    v_target := nullif(p_payload->>'target', '');
    if v_target is null or v_target not in
        ('sub_fan', 'main_fan', 'heater', 'room_light', 'bath_fan', 'blanket') then
      raise exception '기기는 sub_fan·main_fan·heater·room_light·bath_fan·blanket 중 하나입니다'
        using errcode = '22023';
    end if;
    if jsonb_typeof(p_payload->'power') is distinct from 'boolean' then
      raise exception 'power 는 true/false 여야 합니다' using errcode = '22023';
    end if;
  elsif p_kind = 'speaker_volume' then
    if jsonb_typeof(p_payload->'volume') is distinct from 'number' then
      raise exception 'volume 은 숫자여야 합니다' using errcode = '22023';
    end if;
    v_volume := (p_payload->>'volume')::integer;
    if v_volume < 0 or v_volume > 100 then
      raise exception '볼륨은 0~100 사이입니다' using errcode = '22023';
    end if;
  elsif p_kind = 'speaker_stop' then
    null;  -- payload 없음
  else
    raise exception '알 수 없는 명령 종류입니다: %', coalesce(p_kind, 'null') using errcode = '22023';
  end if;

  insert into public.iot_commands (kind, payload, status, requested_by)
  values (p_kind, p_payload, 'pending', auth.uid())
  returning id into v_id;

  return v_id;
end;
$$;

revoke all on function public.enqueue_iot_command(text, jsonb) from public, anon;
grant execute on function public.enqueue_iot_command(text, jsonb) to authenticated;

-- 5) VM 워커 → 명령 집기 ------------------------------------------------------
--   토큰은 iot_snapshots 푸시와 같은 값(sha256 해시로만 DB에 있다).
--   2분 넘게 running 인 행은 워커가 죽은 것으로 보고 failed 로 정리한다.
create or replace function public.claim_iot_commands(p_token_hash text, p_limit integer default 5)
returns setof public.iot_commands
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_expected text;
  v_limit integer := least(greatest(coalesce(p_limit, 5), 1), 20);
begin
  select s.iot_push_token_sha256 into v_expected
  from app_private.settings as s
  where s.singleton = true;

  if v_expected is null or v_expected = '' then
    raise exception 'IoT 푸시가 아직 설정되지 않았습니다' using errcode = '42501';
  end if;
  if p_token_hash is null or p_token_hash <> v_expected then
    raise exception '워커 토큰이 올바르지 않습니다' using errcode = '42501';
  end if;

  update public.iot_commands
     set status = 'failed',
         result_text = coalesce(result_text, 'VM 워커가 응답하지 않아 실패 처리했습니다(2분 초과)'),
         finished_at = now(),
         updated_at = now()
   where status = 'running'
     and claimed_at < now() - interval '2 minutes';

  return query
    with picked as (
      select c.id
      from public.iot_commands as c
      where c.status = 'pending'
      order by c.created_at
      limit v_limit
      for update skip locked
    )
    update public.iot_commands as c
       set status = 'running',
           claimed_at = now(),
           updated_at = now()
      from picked
     where c.id = picked.id
    returning c.*;
end;
$$;

revoke all on function public.claim_iot_commands(text, integer) from public, anon, authenticated;
grant execute on function public.claim_iot_commands(text, integer) to anon, authenticated;

-- 6) VM 워커 → 완료 처리 ------------------------------------------------------
create or replace function public.complete_iot_command(
  p_token_hash text,
  p_id uuid,
  p_status text,
  p_result text default null
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_expected text;
begin
  select s.iot_push_token_sha256 into v_expected
  from app_private.settings as s
  where s.singleton = true;

  if v_expected is null or v_expected = '' then
    raise exception 'IoT 푸시가 아직 설정되지 않았습니다' using errcode = '42501';
  end if;
  if p_token_hash is null or p_token_hash <> v_expected then
    raise exception '워커 토큰이 올바르지 않습니다' using errcode = '42501';
  end if;
  if p_status is null or p_status not in ('done', 'failed') then
    raise exception '완료 상태는 done 또는 failed 입니다' using errcode = '22023';
  end if;

  update public.iot_commands
     set status = p_status,
         result_text = left(coalesce(p_result, result_text), 500),
         finished_at = now(),
         updated_at = now()
   where id = p_id
     and status in ('pending', 'running');
end;
$$;

revoke all on function public.complete_iot_command(text, uuid, text, text) from public, anon, authenticated;
grant execute on function public.complete_iot_command(text, uuid, text, text) to anon, authenticated;

-- 7) 최근 명령 읽기 (화면 '최근 원격 제어' 한 줄) -----------------------------
create or replace function public.get_recent_iot_commands(p_limit integer default 8)
returns table (
  id uuid,
  kind text,
  payload jsonb,
  status text,
  result_text text,
  created_at timestamptz,
  finished_at timestamptz
)
language plpgsql
stable
security definer
set search_path = ''
as $$
begin
  if not public.is_representative() then
    raise exception '대표 계정만 볼 수 있습니다' using errcode = '42501';
  end if;

  return query
    select c.id, c.kind, c.payload, c.status, c.result_text, c.created_at, c.finished_at
    from public.iot_commands as c
    order by c.created_at desc
    limit least(greatest(coalesce(p_limit, 8), 1), 30);
end;
$$;

revoke all on function public.get_recent_iot_commands(integer) from public, anon;
grant execute on function public.get_recent_iot_commands(integer) to authenticated;

-- 8) Realtime 등록 — 명령 상태가 바뀌면 화면이 바로 받는다 --------------------
do $$
begin
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime'
      and schemaname = 'public'
      and tablename = 'iot_commands'
  ) then
    alter publication supabase_realtime add table public.iot_commands;
  end if;
end;
$$;
