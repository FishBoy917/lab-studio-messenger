-- ============================================================================
-- 📝 네이버 블로그 원자료함 평일 09:00 자동 등록 — schedule_plan 슬롯 (2026-12-26 BR-4 · 별도 SQL 카드)
--   대표님 지시(2026-12-26 03:11·03:20 KST): "집 서버가 정해진 시간에 내용 채울 수 있도록 시간 배정하면 되는거 아닌가?"
--   동작: 평일(월~금) 09:00 KST 서버 루틴러너(mw_routines.tick · detail.runner='server')가
--         handle_blog_handoff → mw_blog_handoff.handoff 를 실행해
--         노션 「📝 블로그 원자료함」 DB(441670c1-3c75-81e7-88ab-d5c4c4d6738a)에
--         상태='원자료 대기' 행 1건을 만든다(7:3 · 하루 1건 · 중복 0 · 자격 후보 없으면 skipped).
--   · 평일만: weekdays = '{1,2,3,4,5}' (1=월 … 5=금 · 공휴일 예외 없음 — 필요하면 skip_dates 에 날짜 추가)
--   · 하루 1회: schedule_runs (slot_key, run_date, attempt=1) 규칙 그대로 — 같은 날 이미 기록이 있으면 다시 돌지 않는다
--   · 실패: partial + evidence.failure_class='transient' → 루틴 자동 재시도(즉시→5→15분 · 최대 3회) → failed + 메신저 경고
--   · 끄기: update public.schedule_plan set enabled = false, updated_at = now() where slot_key = 'blog-raw-0900';
--   적용: Supabase SQL 1회 실행(멱등 · on conflict do nothing). 실행은 카드 밖 운영 1회.
--   되돌리기(슬롯만 제거 · 기록은 남겨도 무해):
--     delete from public.schedule_plan where slot_key = 'blog-raw-0900';
--   확인(읽기):
--     select slot_key, title, detail->>'handler' as handler, enabled, weekdays::text, start_min, end_min, grace_min
--       from public.schedule_plan where slot_key = 'blog-raw-0900';
--     → handler='blog_handoff' · enabled=true · weekdays {1,2,3,4,5} · start_min 540(09:00) · end_min 570(09:30) · grace_min 90
-- ============================================================================

insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category, assignee,
   action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates)
values
  ('blog-raw-0900', 'slot', 'work', '{1,2,3,4,5}', 540, 570,
   '📝 네이버 블로그 원자료 1건 등록 (평일 09:00)',
   '{"runner":"server","handler":"blog_handoff","note":"평일 09:00 — 노션 📝 블로그 원자료함에 상태=원자료 대기 1건 (일상 7 : 제휴 3 · 중복 0 · 후보 없으면 skipped)"}'::jsonb,
   '블로그', '루다', '', 90, true, 62, true, null, '{}')
on conflict (slot_key) do nothing;
