-- ============================================================================
-- 🎬 눈깜빡 롱폼 자동 컴필레이션 — 매일 점검 슬롯 (2026-12-25 NY-B · 별도 SQL 카드)
--   대표님 지시(2026-12-25 09:3x KST): "합쳐서 협의 올려요. 생각 날 때 적용해야지.."
--   동작: 매일 05:10 KST 서버 루틴러너가 handle_compile 을 실행 →
--         눈깜빡 대상 쇼츠(승인·업로드 완료·1,000회 이상·15초 이상·이전 롱폼 미사용)의 누적 길이를 자동 합산 →
--         ≥ 480초(8분)면 롱폼 MP4 1편을 만들어 mp4_reviews(pending · format='longform') 로 올린다.
--         미달이면 skipped(빠른 종료 · 조회만) · 결재 대기/승인 롱폼이 있으면 새로 만들지 않는다(동시 1편).
--   날짜 하드코딩 없음 — 조건은 데이터(누적 길이)로만 판단한다.
--   적용: Supabase SQL 1회 실행(멱등 · on conflict do nothing). 실행은 카드 밖 운영 1회.
--   되돌리기: update public.schedule_plan set enabled = false, updated_at = now() where slot_key = 'longform-nyun-daily';
--   확인(읽기):
--     select slot_key, title, detail->>'handler' as handler, enabled, weekdays, start_min, end_min
--       from public.schedule_plan where slot_key = 'longform-nyun-daily';
--     → handler='compile' · enabled=true · start_min 310(05:10) · end_min 360(06:00) · weekdays {1..7}
-- ============================================================================

insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category, assignee,
   action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates)
values
  ('longform-nyun-daily', 'slot', 'work', '{1,2,3,4,5,6,7}', 310, 360,
   '눈깜빡 롱폼 자동 감지 (누적 ≥ 480초 → 컴필레이션)',
   '{"runner":"server","handler":"compile","channel":"nyunkkambbak","format":"longform","note":"대상 쇼츠 누적 길이 자동 합산 ≥ 480초 → 롱폼 1편 pending"}'::jsonb,
   '제작', '루다', '', 90, true, 46, true, null, '{}')
on conflict (slot_key) do nothing;
