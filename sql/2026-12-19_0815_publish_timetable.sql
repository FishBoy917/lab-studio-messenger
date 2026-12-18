-- ============================================================================
-- 🕙 공개 시간표 확정 반영 (2026-12-19 08:02 대표님 확정 · 현업 회의안)
--    모아 #d1d9f098 · 마크 #6319f2aa 합의(통과) · worker/mw_publish.py PUBLISH_SLOTS 와 같은 내용
--    정정(08:2x · #58062 · 모아 #5bb182a6 · 마크 #7185606c 합의):
--      벡터 라이더 랩은 라이더가 오토바이 위에서 보는 시간(10~20시) 기준 **10:00 공개**(월·목),
--      18:30 슬롯은 폐지 → 10:00 · 12:00 · 16:00 체계.
--
--   확정 시간표 (KST)
--     · 10:00  쉼표의자리(comma, 매일) · 벡터 라이더 랩(vector, 월·목)
--     · 12:00  눈깜빡(nyunkkambbak, 매일) · 등대지기(lighthouse, 화·금)
--     · 16:00  쉼표 직구템(commafinds, 매일)
--     · 가끔,상추(gakkeum): 정규 편성 없음 — 소재 생길 때 수시/긴급 편성(다음 비쇼핑 공개 시각 10:00·12:00·16:00)
--     · 기존 21:00·23:00 상품 공개 타임 폐지 (publish-2130 / publish-2330)
--
--   kind='publish' 행은 W1 표시 전용(runner 없음) · judged=false 라 상태는 '예정'으로 보인다.
--   적용 전 백업: work/sched/backup_schedule_plan_publish_20261219.json
-- ============================================================================

begin;

-- 1) 구 공개 슬롯 삭제 (21:30·23:30 포함 · schedule_runs 0건 확인)
delete from public.schedule_plan
 where kind = 'publish'
   and slot_key in ('publish-0830', 'publish-0930', 'publish-1200', 'publish-1500',
                    'publish-2130', 'publish-2330');

-- 2) 새 공개 슬롯 5개 등록 ------------------------------------------------------
insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category,
   assignee, action_name, grace_min, judged, sort_order, enabled)
values
  ('publish-1000', 'publish', 'work', '{1,2,3,4,5,6,7}', 600, 600, '쉼표의자리 공개',
   '{"channel":"comma","time":"10:00","promo_slot":"promo-1000"}'::jsonb,
   '공개', '—', '', 0, false, 50, true),

  ('publish-1000-vector', 'publish', 'work', '{1,4}', 600, 600, '벡터 라이더 랩 공개',
   '{"channel":"vector","time":"10:00"}'::jsonb,
   '공개', '—', '', 0, false, 51, true),

  ('publish-1200', 'publish', 'work', '{1,2,3,4,5,6,7}', 720, 720, '눈깜빡 공개',
   '{"channel":"nyunkkambbak","time":"12:00"}'::jsonb,
   '공개', '—', '', 0, false, 52, true),

  ('publish-1200-lighthouse', 'publish', 'work', '{2,5}', 720, 720, '등대지기 공개',
   '{"channel":"lighthouse","time":"12:00"}'::jsonb,
   '공개', '—', '', 0, false, 53, true),

  ('publish-1600', 'publish', 'work', '{1,2,3,4,5,6,7}', 960, 960, '쉼표 직구템 공개',
   '{"channel":"commafinds","time":"16:00","promo_slot":"promo-1600"}'::jsonb,
   '공개', '—', '', 0, false, 54, true)
on conflict (slot_key) do update set
  kind = excluded.kind, layer = excluded.layer, weekdays = excluded.weekdays,
  start_min = excluded.start_min, end_min = excluded.end_min, title = excluded.title,
  detail = excluded.detail, category = excluded.category, assignee = excluded.assignee,
  action_name = excluded.action_name, grace_min = excluded.grace_min, judged = excluded.judged,
  sort_order = excluded.sort_order, enabled = true, once_date = null, updated_at = now();

-- 3) rest-0700 제목의 옛 공개 시각 문구 정리 (08:30 → 10:00) -----------------------
update public.schedule_plan
   set title = replace(title, '(08:30 공개)', '(10:00 공개)'), updated_at = now()
 where slot_key = 'rest-0700'
   and title like '%08:30 공개%';

commit;
