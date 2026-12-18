-- Lab Studio 관제실 — 🌡️ 계절 가전 자동화 스위치 (2026-12-14 대표님 지시 / 2026-12-18 제빙기 추가)
-- 별도 Supabase 프로젝트(lab-messenger)에만 적용. Rider Log와 무관.
--
-- 왜 필요한가
--   에어컨·가습기·제빙기처럼 계절에 따라 꺼 두는 가전은, 옵션이 ON일 때만 습도·온도 조건에 따라
--   자동 제어되고 OFF면 자동 제어에서 빠져야 한다(대표님 지시). 스위치 상태는 여기 표에 남기고,
--   GCP VM `iot_automation_daemon.py`·`iot_mcp_server.py`가 토큰 RPC로 읽어 판단에 쓴다.
--
-- 제빙기 (2026-12-18)
--   - 좌석: 5번 멀티탭 4구(5-4)
--   - 계절: 여름(6~9월)만 자동 제어
--   - 온도: 26.5°C 이상 ON, 25.0°C 이하 OFF
--   - 안전장치: Tuya countdown 5시간(18000초) 자동 OFF
--   - 겨울 충돌 방지: 5-4는 겨울에 전기포트(굿모닝 05:00-10:59, 10분 자동 OFF)
--     → VM 규칙에서 계절 게이트로 분리 필요
--
-- 구조
--   브라우저(대표 로그인)  --set_iot_seasonal_switch()-->  public.iot_seasonal_switches
--   GCP VM(데몬·워커·MCP)  --get_iot_seasonal_switches(토큰 sha256)-->  읽기 (60초 캐시)
--
--   * 쓰기는 대표 계정의 RPC 한 곳뿐이다. 화면은 표를 직접 UPDATE 하지 않는다.
--   * VM은 iot_snapshots 푸시와 같은 토큰(sha256)으로 읽는다. 토큰 원문은 DB에 없다.
--   * 기기 전원을 직접 켜고 끄는 값이 아니다 — '자동 제어 대상에 넣을지'만 정한다.

-- 1) 표 -----------------------------------------------------------------------
create table if not exists public.iot_seasonal_switches (
  key text primary key,
  label text not null,
  seat text,
  note text,
  enabled boolean not null default true,
  sort_order integer not null default 0,
  updated_by uuid,
  updated_at timestamptz not null default now()
);

comment on table public.iot_seasonal_switches is
  '계절 가전 자동화 스위치 6종(가습기·에어컨(냉방)·온풍기·전기장판·제빙기·전기포트). enabled=false 면 자동 제어에서 빠진다.';
comment on column public.iot_seasonal_switches.seat is '멀티탭 구멍 표기(예: 5-3). 플러그·IR 기기는 비어 있다.';
comment on column public.iot_seasonal_switches.note is '화면에 그대로 보여 주는 한 줄 설명(끄면 무엇이 멈추는지).';

-- 2) 초기값 — 2026-12-14 대표님 확정 / 2026-12-18 제빙기 추가
--   가습기 OFF(아직 5-3에 꺼내 연결하지 않음) · 에어컨(냉방) OFF(겨울) · 온풍기 ON(겨울 사용 중) · 전기장판 ON
--   제빙기 ON(여름 26.5°C 이상 ON · 25.0°C 이하 OFF · 5시간 자동 OFF 안전장치 · 겨울은 전기포트 좌석)
--   전기포트(겨울 5-4, 굿모닝 05:00-10:59에 켜고 10분 뒤 OFF)
insert into public.iot_seasonal_switches (key, label, seat, note, enabled, sort_order) values
  ('humidifier', '가습기', '5-3',
   '실내 습도 45% 이하에서 켜고 55% 이상에서 끄는 자동 제어를 멈춥니다.', false, 10),
  ('cooling', '에어컨(냉방)', null,
   '더울 때 에어컨을 자동으로 켜고 끄는 4단계 냉방만 멈춥니다(선풍기 단계는 그대로).', false, 20),
  ('heater', '온풍기', null,
   '시간대별 목표 온도(아침·점심·저녁·심야)에 맞춘 자동 켜기·끄기를 멈춥니다.', true, 30),
  ('blanket', '전기장판', null,
   '자동으로 켜지 않고, 취침 감지 판정에서도 뺍니다(끄는 정리는 그대로).', true, 40),
  ('ice_maker', '제빙기', '5-4',
   '여름(6~9월) 26.5°C 이상 ON · 25.0°C 이하 OFF · 5시간 자동 OFF 안전장치 · 겨울은 전기포트 좌석', true, 50),
  ('winter_kettle', '전기포트(겨울)', '5-4',
   '겨울(10~5월) 05:00~10:59에 자동으로 켜고 10분 뒤 자동으로 끕니다.', true, 60)
on conflict (key) do nothing;

-- 3) RLS ---------------------------------------------------------------------
alter table public.iot_seasonal_switches enable row level security;

drop policy if exists iot_seasonal_switches_representative_read on public.iot_seasonal_switches;
create policy iot_seasonal_switches_representative_read on public.iot_seasonal_switches
  for select to authenticated using (public.is_representative());

revoke all on public.iot_seasonal_switches from anon, authenticated;
grant select on public.iot_seasonal_switches to authenticated;
grant select, insert, update, delete on public.iot_seasonal_switches to service_role;

-- 4) 대표 화면 → 스위치 바꾸기 ------------------------------------------------
create or replace function public.set_iot_seasonal_switch(p_key text, p_enabled boolean)
returns public.iot_seasonal_switches
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_row public.iot_seasonal_switches;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 계절 가전 스위치를 바꿀 수 있습니다' using errcode = '42501';
  end if;
  -- Updated keys to include 'ice_maker' and 'winter_kettle'
  if p_key is null or p_key not in ('humidifier', 'cooling', 'heater', 'blanket', 'ice_maker', 'winter_kettle') then
    raise exception '알 수 없는 계절 가전입니다: %', coalesce(p_key, 'null') using errcode = '22023';
  end if;
  if p_enabled is null then
    raise exception 'enabled 는 true/false 여야 합니다' using errcode = '22023';
  end if;

  update public.iot_seasonal_switches
     set enabled = p_enabled,
         updated_by = auth.uid(),
         updated_at = now()
   where key = p_key
  returning * into v_row;

  if v_row.key is null then
    raise exception '계절 가전 스위치 행이 없습니다: %', p_key using errcode = 'P0002';
  end if;

  return v_row;
end;
$$;

revoke all on function public.set_iot_seasonal_switch(text, boolean) from public, anon;
grant execute on function public.set_iot_seasonal_switch(text, boolean) to authenticated;

-- 5) VM(데몬·워커·MCP) → 스위치 읽기 -----------------------------------------
--   iot_snapshots 푸시와 같은 토큰(sha256). claim_iot_commands 와 같은 방식이다.
--   VM의 iot_automation_daemon.py는 이 함수를 호출하여 계절별 규칙을 적용한다.
--   - 여름(6~9월): 'ice_maker'와 'cooling'이 활성화된 경우, 실내 온도에 따라 5-4(제빙기) 또는 에어컨(냉방)을 제어한다.
--     - 제빙기: 26.5°C 이상 ON, 25.0°C 이하 OFF. 5시간(18000초) countdown 안전장치.
--     - 에어컨(냉방): 26.5°C 이상 ON, 25.0°C 이하 OFF.
--   - 겨울(10~5월): 'heater'와 'blanket'이 활성화된 경우, 목표 온도에 따라 온풍기/전기장판을 제어한다.
--     - 5-4 구멍은 겨울에 전기포트(주전자)가 사용되므로, 제빙기 규칙은 이 기간에 비활성화된다.
--       (iot_mcp_server.py의 winter_kettle_rule과 충돌 방지 로직 필요)
create or replace function public.get_iot_seasonal_switches(p_token_hash text)
returns table (
  key text,
  label text,
  seat text,
  note text,
  enabled boolean,
  sort_order integer,
  updated_at timestamptz
)
language plpgsql
stable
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

  return query
    select t.key, t.label, t.seat, t.note, t.enabled, t.sort_order, t.updated_at
    from public.iot_seasonal_switches as t
    order by t.sort_order, t.key;
end;
$$;

revoke all on function public.get_iot_seasonal_switches(text) from public, anon, authenticated;
grant execute on function public.get_iot_seasonal_switches(text) to anon, authenticated;

-- 6) Realtime 등록 — 한 기기에서 스위치를 바꾸면 다른 화면도 바로 따라간다 ----
do $$
begin
  -- Check if the table is already added to the publication
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime'
      and schemaname = 'public'
      and tablename = 'iot_seasonal_switches'
  ) then
    -- If not, add the table to the publication
    alter publication supabase_realtime add table public.iot_seasonal_switches;
  end if;
end;
$$;
