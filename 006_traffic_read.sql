-- 📊 트래픽 자동 수집 — 직전 스냅샷 읽기 통로
-- 30분 자동 수집(GitHub Actions)이 직전 스냅샷의 '추적 영상 목록'과 제휴 3사 수치를 이어받아
-- 새 스냅샷을 쌓을 수 있도록, push와 같은 푸시 토큰(sha256)으로 최신 payload 1건만 돌려준다.
-- (RLS로 authenticated 대표만 읽을 수 있는 표를 service_role 없이 읽기 위한 SECURITY DEFINER 함수)

create or replace function public.get_latest_traffic_payload(p_token_hash text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_expected text;
  v_payload jsonb;
begin
  select s.iot_push_token_sha256 into v_expected
  from app_private.settings as s
  where s.singleton = true;

  if v_expected is null or v_expected = '' then
    raise exception '트래픽 푸시가 아직 설정되지 않았습니다' using errcode = '42501';
  end if;

  if p_token_hash is null or p_token_hash <> v_expected then
    raise exception '푸시 토큰이 올바르지 않습니다' using errcode = '42501';
  end if;

  select t.payload into v_payload
  from public.traffic_snapshots as t
  order by t.captured_at desc, t.created_at desc
  limit 1;

  return v_payload;
end;
$$;

comment on function public.get_latest_traffic_payload(text) is
  '푸시 토큰으로 최신 traffic_snapshots.payload 1건을 읽는다(자동 수집이 추적 영상·제휴 수치를 이어받을 때 사용).';

revoke all on function public.get_latest_traffic_payload(text) from public;
grant execute on function public.get_latest_traffic_payload(text) to anon, authenticated;
