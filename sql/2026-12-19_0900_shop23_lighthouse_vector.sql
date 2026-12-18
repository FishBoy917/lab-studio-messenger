-- ============================================================================
-- 🛒 등대지기·벡터 쇼핑 쇼츠 — 서버 23:00 하루 1편 편성 (2026-12-19)
-- 대표님 지시 #58085 · 추가 #58097("물론 지금은 내가 승인해야 하지만..")
-- 모아 #120e49a1 · 마크 #10873bd9 협의 [통과]
--
--   · 기존 12-17 3채널 맞춤 쇼핑 쇼츠 구 편성(월 1편 · 화 15:00 벡터 · 수 10:00 등대 · 일 10:00 가끔)은 비활성화.
--   · 제작 슬롯 shop23-produce-1030 (매일 10:30–11:20 · handler shop23)
--       → [쇼핑쇼츠] 대기열 1건을 A1 파이프라인 제작(제작회의 게이트·마크 검수) → mp4_reviews pending(대표님 승인 대기)
--   · 공개 표시 슬롯 publish-2300-shop (매일 23:00 · kind publish)
--       → 대표님 승인(approved) 뒤 mw_a1_followup → mw_upload.upload_review 가
--         mw_publish.next_shop23_publish_at 으로 그날 23:00 의 가장 이른 빈 슬롯(하루 1편)을 publishAt 예약
--   · 다른 채널 정규 공개 시간표(쉼표 10:00 · 직구템 16:00 · 눈깜빡 12:00 · 등대 12:00 화금 · 벡터 10:00 월목)는 불변.
-- ============================================================================

begin;

insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category, assignee,
   action_name, grace_min, judged, sort_order, enabled)
values
  ('shop23-produce-1030', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 630, 680,
   '등대·벡터 쇼핑 쇼츠 제작 (대기열 1건 · 23:00 공개)',
   '{"runner":"server","handler":"shop23","publish_track":"shop23","channels":["lighthouse","vector"],"note":"[쇼핑쇼츠] 대기열 1건 → A1 제작 → 대표님 승인(pending) → 23:00 예약 공개"}'::jsonb,
   '제작', '루다', '🛒-등대-벡터-쇼핑-쇼츠-기존-비활성화-및-서버-23시-하루-1편-편성', 30, false, 66, true),
  ('publish-2300-shop', 'publish', 'work', '{1,2,3,4,5,6,7}'::smallint[], 1380, 1380,
   '등대지기·벡터 쇼핑 쇼츠 공개 (하루 1편)',
   '{"time":"23:00","channels":["lighthouse","vector"],"publish_track":"shop23","note":"승인본 1건을 하루 1편씩 23:00 예약 공개(publishAt)"}'::jsonb,
   '공개', '—', '', 0, false, 55, true)
on conflict (slot_key) do update
  set kind = excluded.kind,
      layer = excluded.layer,
      weekdays = excluded.weekdays,
      start_min = excluded.start_min,
      end_min = excluded.end_min,
      title = excluded.title,
      detail = excluded.detail,
      category = excluded.category,
      assignee = excluded.assignee,
      action_name = excluded.action_name,
      grace_min = excluded.grace_min,
      judged = excluded.judged,
      sort_order = excluded.sort_order,
      enabled = excluded.enabled,
      updated_at = now();

commit;
