-- ============================================================================
-- 🗓️ [W1] 주간 시간표 실시간 갱신 — public.schedule_plan 을 Realtime 발행 대상에 추가
-- 2026-12-23 · 루다 (handoff 📋-시간표-슬롯-등록-시-자동-화면-갱신…)
-- 배경: #week 화면이 schedule_plan 변경을 구독해도, 이 표가 supabase_realtime 발행에
--       없으면 서버가 구독을 거부한다(Unable to subscribe to changes ...). pg_publication_tables 실측 2026-12-23 11:41 KST.
-- 범위: 발행 목록에 표 이름 1개 추가뿐 — 표 구조·RLS·데이터 변경 없음. 여러 번 실행해도 안전.
-- 되돌리기: alter publication supabase_realtime drop table public.schedule_plan;
-- ============================================================================
do $$
begin
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime'
      and schemaname = 'public'
      and tablename = 'schedule_plan'
  ) then
    alter publication supabase_realtime add table public.schedule_plan;
  end if;
end
$$;
