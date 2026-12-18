-- Lab Studio 사내 메신저 — 🔊 구글 미니 스피커 로컬 볼륨 (2026-12-18, #829772e2 Step B)
--   대표 화면 #mini-spk-* → enqueue_iot_command('mini_speaker_volume', {volume, mute, label})
--   미니PC 워커(worker/mw_mini_speaker.py) → claim_mini_speaker_commands() → pychromecast 로 실행
--   GCP VM 워커의 claim_iot_commands() 는 kind='mini_speaker_volume' 을 집어 가지 않는다.
--   야간(22:30~07:00 KST) 잠금은 화면 · 이 함수 · 워커 세 곳에서 막는다.

-- 1) kind 허용 ---------------------------------------------------------------
alter table public.iot_commands drop constraint if exists iot_commands_kind_chk;
alter table public.iot_commands add constraint iot_commands_kind_chk
  check (kind in ('outlet', 'life_mode', 'speaker_volume', 'speaker_stop', 'device_seq', 'mini_speaker_volume'));

-- 2) enqueue_iot_command — mini_speaker_volume 검증 + 야간 차단 ----------------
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
  v_kst time := (now() at time zone 'Asia/Seoul')::time;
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
  elsif p_kind = 'mini_speaker_volume' then
    -- 구글 미니 스피커 로컬 볼륨 (미니PC 전용). 야간 22:30~07:00 KST 잠금.
    if v_kst >= time '22:30' or v_kst < time '07:00' then
      raise exception '야간(22:30~07:00)에는 볼륨을 변경할 수 없습니다.'
        using errcode = '54000';
    end if;
    if jsonb_typeof(p_payload->'volume') is distinct from 'number' then
      raise exception 'volume 은 숫자여야 합니다' using errcode = '22023';
    end if;
    v_volume := (p_payload->>'volume')::integer;
    if v_volume < 0 or v_volume > 100 then
      raise exception '볼륨은 0~100 사이입니다' using errcode = '22023';
    end if;
    if p_payload ? 'mute' and jsonb_typeof(p_payload->'mute') <> 'boolean' then
      raise exception 'mute 는 true/false 여야 합니다' using errcode = '22023';
    end if;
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

-- 3) VM 워커 claim — mini_speaker_volume 은 제외 -------------------------------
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
     and kind <> 'mini_speaker_volume'
     and claimed_at < now() - interval '2 minutes';

  return query
    with picked as (
      select c.id
      from public.iot_commands as c
      where c.status = 'pending'
        and c.kind <> 'mini_speaker_volume'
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

-- 4) 미니PC 워커 claim — mini_speaker_volume 전용 ------------------------------
create or replace function public.claim_mini_speaker_commands(p_token_hash text, p_limit integer default 5)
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
         result_text = coalesce(result_text, '서버 워커가 응답하지 않아 실패 처리했습니다(2분 초과)'),
         finished_at = now(),
         updated_at = now()
   where status = 'running'
     and kind = 'mini_speaker_volume'
     and claimed_at < now() - interval '2 minutes';

  return query
    with picked as (
      select c.id
      from public.iot_commands as c
      where c.status = 'pending'
        and c.kind = 'mini_speaker_volume'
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

revoke all on function public.claim_mini_speaker_commands(text, integer) from public, anon, authenticated;
grant execute on function public.claim_mini_speaker_commands(text, integer) to anon, authenticated;
