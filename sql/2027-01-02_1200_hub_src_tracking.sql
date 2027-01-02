-- ============================================================================
-- 🔗 hub ?src= 유입 구분자 기록 (HUB-SRC · 2027-01-02 · 범용 platform-YYYYMMDD)
--
--   배경: 카카오톡 채널(쉼표 특가노트) 파일럿 선행 조건 ② — 소식별 hub 링크를
--         `hub.html?src=kakao-YYYYMMDD` 처럼 구분해 유입을 측정한다.
--   원칙: kakao 전용 분기 금지 — `?src={platform}-{YYYYMMDD}` 범용. 영문/숫자/-/_ 1~40자만 저장,
--         형식 밖 값은 null 로 기록(비콘 자체는 종전대로 동작 · 기존 2인자 호출도 그대로 유효).
--   변경(멱등):
--     1) public.flyer_events.src text 컬럼 추가(null 허용)
--     2) public.record_flyer_event(p_slug text, p_kind text, p_src text default null) 로 교체
--        (구 2인자 오버로드 drop 후 생성 — 2인자 호출은 p_src 기본값 null 로 계속 동작)
--     3) 실행 권한 재부여: anon · authenticated · service_role (구 함수와 동일)
--   되돌리기:
--     drop function if exists public.record_flyer_event(text, text, text);
--     -- 구 2인자 함수 복원은 sql/2026-12-30_1200_flyer_schedule.sql §2 그대로 실행
--     alter table public.flyer_events drop column if exists src;
-- ============================================================================

alter table public.flyer_events add column if not exists src text;
comment on column public.flyer_events.src is '유입 구분자 — hub.html?src={platform}-{YYYYMMDD} (예: kakao-20270103). 영문/숫자/-/_ 1~40자만 저장 · 형식 밖은 null (2027-01-02 HUB-SRC)';

drop function if exists public.record_flyer_event(text, text);

create or replace function public.record_flyer_event(p_slug text, p_kind text, p_src text default null)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  v_id uuid;
  v_cnt integer;
  v_src text := nullif(btrim(coalesce(p_src, '')), '');
begin
  if p_kind is null or p_kind not in ('hub_view','hub_click') then
    return 0;
  end if;
  -- 범용 구분자 검증 — {platform}-{YYYYMMDD} 등 영문/숫자/-/_ 1~40자만 저장(형식 밖은 null · 버리지 않음)
  if v_src is not null and v_src !~ '^[A-Za-z0-9_-]{1,40}$' then
    v_src := null;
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
  insert into public.flyer_events (flyer_id, event_kind, src) values (v_id, p_kind, v_src);
  return 1;
end;
$$;

grant execute on function public.record_flyer_event(text, text, text) to anon, authenticated, service_role;
revoke all on function public.record_flyer_event(text, text, text) from public;   -- 구 함수와 같은 권한(anon·authenticated·service_role·postgres 만 EXECUTE)

comment on function public.record_flyer_event(text, text, text) is '허브 비콘 기록 — hub_view / hub_click + 유입 구분자 src(선택 · {platform}-{YYYYMMDD} 범용). anon 허용 · 같은 글 24h 상한 유지 (2027-01-02 HUB-SRC)';

-- 확인(읽기):
--   select column_name, data_type from information_schema.columns where table_name='flyer_events' and column_name='src';
--   select proname, pg_get_function_identity_arguments(oid) from pg_proc where proname='record_flyer_event';
--   select r.rolname from pg_roles r ... (grants) — anon/authenticated/service_role execute 확인
