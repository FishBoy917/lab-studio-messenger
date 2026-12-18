-- ============================================================================
-- 🕙 공개 시간표 정정 — 벡터 라이더 랩 18:30 → 10:00 (월·목) · 18:30 슬롯 폐지
-- 2026-12-19 08:2x KST · 대표님 정정 #58062 · 모아 #5bb182a6 · 마크 #7185606c 합의
--   · 벡터 라이더 랩: 라이더가 오토바이 위에서 볼 수 있는 시간(10~20시) 기준 10:00 공개가 안정적,
--     18:30 은 저녁 피크라 부적합(12-17 확정 사항). → publish-1000-vector (10:00, 월·목)
--   · 18:30 슬롯 폐지 → 10:00 · 12:00 · 16:00 체계
--   · 가끔,상추(gakkeum) 수시/긴급 공개 시각: 다음 비쇼핑 공개 시각(10:00·12:00·16:00) 중 가장 빠른 것 (코드 mw_publish.py)
-- 0815_publish_timetable.sql 을 이미 적용한 라이브 DB 에 적용하는 델타.
-- ============================================================================

begin;

update public.schedule_plan
   set slot_key = 'publish-1000-vector',
       start_min = 600,
       end_min = 600,
       weekdays = '{1,4}'::smallint[],
       detail = '{"channel":"vector","time":"10:00"}'::jsonb,
       sort_order = 51,
       updated_at = now()
 where slot_key = 'publish-1830-vector';

update public.schedule_plan
   set sort_order = 50, updated_at = now()
 where slot_key = 'publish-1000' and sort_order <> 50;

update public.schedule_plan
   set sort_order = 52, updated_at = now()
 where slot_key = 'publish-1200' and sort_order <> 52;

update public.schedule_plan
   set sort_order = 53, updated_at = now()
 where slot_key = 'publish-1200-lighthouse' and sort_order <> 53;

update public.schedule_plan
   set sort_order = 54, updated_at = now()
 where slot_key = 'publish-1600' and sort_order <> 54;

commit;
