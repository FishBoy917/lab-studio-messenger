-- ============================================================================
-- 🛠️ [스케줄 자동복구] 01:00·03:00 produce 핸들러 연결 + schedule_runs 'missed' 상태
-- 2026-12-19 07:30 KST · 모아 #64952a50 · 마크 #88973d56 제작회의 합의안
--   1) night-shop-0100(쇼핑 2채널) · night-nonshop-0300(비쇼핑) 을 서버 루틴 러너의 produce 핸들러에 연결
--      · night-shop-0100   → detail.targets: comma(쉼표의자리)×2 · commafinds(쉼표 직구템)×2
--      · night-nonshop-0300 → 요일별 채널은 이미 detail 의 mon..sun 배열(한글 채널명)을 그대로 쓴다
--      · detail.reschedule=true → 미완료(missed) 시 07:15 스캔으로 당일 빈 공실(rest)로 자동 이관 대상
--   2) schedule_runs.status CHECK 에 'missed' 추가
--      (예정 시각+유예 경과 후에도 기록이 없는 제작 슬롯을 자동 'missed' 로 마킹한다)
-- ============================================================================

-- 1) 미완료 슬롯 자동 처리 매핑 -------------------------------------------------
update public.schedule_plan
   set detail = coalesce(detail, '{}'::jsonb) || jsonb_build_object(
         'runner', 'server',
         'handler', 'produce',
         'reschedule', true,
         'targets', jsonb_build_array(
           jsonb_build_object('channel', 'comma', 'count', 2),
           jsonb_build_object('channel', 'commafinds', 'count', 2)
         )
       ),
       updated_at = now()
 where slot_key = 'night-shop-0100';

update public.schedule_plan
   set detail = coalesce(detail, '{}'::jsonb) || jsonb_build_object(
         'runner', 'server',
         'handler', 'produce',
         'reschedule', true
       ),
       updated_at = now()
 where slot_key = 'night-nonshop-0300';

-- 2) schedule_runs.status 에 'missed' 허용 --------------------------------------
alter table public.schedule_runs
  drop constraint if exists schedule_runs_status_check;

alter table public.schedule_runs
  add constraint schedule_runs_status_check
  check (status = any (array['running', 'retry', 'done', 'partial', 'skipped', 'failed', 'missed']));
