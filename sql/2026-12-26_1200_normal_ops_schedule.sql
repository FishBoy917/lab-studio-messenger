-- ============================================================================
-- 2026-12-26 정상 운영 주간 시간표 전환 — schedule_plan 슬롯 (SQL 1회)
--   대표님 지시 2026-12-26 10:55 · 10:59 · 11:01 · 11:03 KST
--   배포 순서: ⓞ 사전 게이트(대표 승인 · 루다 pause 완료 · 배포 창) → ⓐ 카드 NS-1 … NS-12(Fast Path) + selfcheck
--             → ⓑ 이 SQL 1회 실행 → ⓒ 워커 재기동 1회(ⓑ·ⓒ 한 창 · 다음 정규 슬롯 시각 회피) → ⓓ 실전 1사이클
--   멱등: on conflict (slot_key) do update → 여러 번 실행해도 같은 결과.
-- ============================================================================

-- ① 신규 반복 슬롯 4개 — #week 반복 골격(모두 category '제작'/'뉴스' → 주간 시간표에 보임)
--   · shop-serial-0100   01:00–05:00  쇼핑 2채널 순차 직렬 큐(1편 완료 → 다음 편 · 05:00 상한)  handler shop_queue
--   · blink-daily-0330   03:30–04:00  눈깜빡 오전 1편(05:10 longform-nyun-daily 전에 끝)        handler produce
--   · blink-daily-1500   15:00–16:00  눈깜빡 오후 1편(글로벌 오후 업로드)                        handler produce
--   · news-backfill-1830 18:30–19:30  비쇼핑 4채널 당일 목표(2편) 미달분만 보충                  handler news_backfill
insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category,
   assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates)
values
  ('shop-serial-0100', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 60, 300,
   '쇼핑 2채널 직렬 생성 (01:00~05:00 · 1편 완료 → 다음 편)',
   '{"runner":"server","handler":"shop_queue","cutoff_min":300,"targets":[{"channel":"comma","count":2},{"channel":"commafinds","count":2}],"note":"쇼핑 2채널 순차 직렬 큐 — 한 번에 1편만(출고·렌더 충돌 방지) · 05:00 상한"}'::jsonb,
   '제작', '루다', '', 30, true, 10, true, null, '{}'),

  ('blink-daily-0330', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 210, 240,
   '눈깜빡 오전 1편 (05:10 롱폼 감지 전)',
   '{"runner":"server","handler":"produce","channel":"nyunkkambbak","channel_name":"눈깜빡","topic":"","memo":"눈깜빡 체감형 쇼츠 — 착시 도표 자동 선정(전체 공개 이력 미사용 도표 우선)","link":"","emergency":true,"daily_target_guard":true,"note":"눈깜빡 정규 일일 쇼츠 — 오전 1편"}'::jsonb,
   '제작', '루다', '', 60, true, 20, true, null, '{}'),

  ('blink-daily-1500', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 900, 960,
   '눈깜빡 오후 1편',
   '{"runner":"server","handler":"produce","channel":"nyunkkambbak","channel_name":"눈깜빡","topic":"","memo":"눈깜빡 체감형 쇼츠 — 착시 도표 자동 선정(전체 공개 이력 미사용 도표 우선)","link":"","emergency":true,"daily_target_guard":true,"note":"눈깜빡 정규 일일 쇼츠 — 오후 1편"}'::jsonb,
   '제작', '루다', '', 60, true, 90, true, null, '{}'),

  ('news-backfill-1830', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 1110, 1170,
   '비쇼핑 미달 보충 (18:30 · 채널별 하루 2편)',
   '{"runner":"server","handler":"news_backfill","note":"비쇼핑 4채널 당일 목표(2편) 미달분만 보충 — 뉴스 3채널 + 눈깜빡"}'::jsonb,
   '뉴스', '루다', '', 30, true, 105, true, null, '{}')
on conflict (slot_key) do update set
  kind = excluded.kind, layer = excluded.layer, weekdays = excluded.weekdays,
  start_min = excluded.start_min, end_min = excluded.end_min, title = excluded.title,
  detail = excluded.detail, category = excluded.category, assignee = excluded.assignee,
  grace_min = excluded.grace_min, judged = excluded.judged, sort_order = excluded.sort_order,
  enabled = true, once_date = null, skip_dates = '{}', updated_at = now();

-- ② 옛 정규 제작 슬롯 4개 — OFF 유지(재활용 안 함) + 대체 슬롯 표시만 detail 에 남긴다.
update public.schedule_plan
   set enabled = false,
       detail = coalesce(detail, '{}'::jsonb) || '{"retired_at":"2026-12-26","retired_note":"정상 운영 전환 — 재활용 안 함(별도 신규 슬롯)"}'::jsonb,
       updated_at = now()
 where slot_key in ('night-shop-0100', 'night-nonshop-0300', 'shop23-produce-1030', 'pre-source-2100');

update public.schedule_plan
   set detail = coalesce(detail, '{}'::jsonb) || '{"replaced_by":"shop-serial-0100"}'::jsonb, updated_at = now()
 where slot_key = 'night-shop-0100';

update public.schedule_plan
   set detail = coalesce(detail, '{}'::jsonb) || '{"replaced_by":["blink-daily-0330","blink-daily-1500","news-backfill-1830"]}'::jsonb, updated_at = now()
 where slot_key = 'night-nonshop-0300';

update public.schedule_plan
   set detail = coalesce(detail, '{}'::jsonb) || '{"replaced_by":"news-0900·1300·1800 + news-backfill-1830"}'::jsonb, updated_at = now()
 where slot_key = 'shop23-produce-1030';

update public.schedule_plan
   set detail = coalesce(detail, '{}'::jsonb) || '{"replaced_by":"뮤즈 캐비넷 04:00부터 3시간 주기 충원(muse-cabinet-3h)"}'::jsonb, updated_at = now()
 where slot_key = 'pre-source-2100';

-- ③ 무효 죽은 행 sunday-audit-0515 삭제 — enabled=false · once_date 2026-12-20 · weekdays {0}(무효) · schedule_runs 0행 확인.
delete from public.schedule_plan where slot_key = 'sunday-audit-0515' and enabled = false;

-- 확인(읽기): 정상 운영 반복 골격
-- select slot_key, category, start_min, end_min, sort_order, enabled from public.schedule_plan
--  where slot_key in ('shop-serial-0100','blink-daily-0330','blink-daily-1500','news-backfill-1830','night-ledger-0400','longform-nyun-daily','news-0900','news-1300','news-1800','cabinet-check-0930','mini-night-2230')
--  order by start_min;
