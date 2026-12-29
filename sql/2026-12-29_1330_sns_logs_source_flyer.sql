-- ============================================================================
-- 📌 전단지 제휴(Threads 전용) 기록 — public.sns_logs.source CHECK 에 'flyer' 추가 (2026-12-29 SG)
--
--   배경: 2026-12-29 SEP-1 `mw_sns.log_flyer_post` / `work/threads_post_lib.record_flyer_post` 가
--         전단지 게시 직후 public.sns_logs 에 1행(source='flyer' · platform='threads' · kind='ad' · status='posted')을
--         남기는데, sns_logs.source CHECK 는 ('routine','followup','test','manual','p2_upload') 5종뿐이라
--         INSERT 가 제약 위반(HTTP 400)으로 실패한다.
--         → 오늘 전단지 2건(양주눈꽃축제 Dhg76WMGqVZ · 그랜드 조선 부산 Dhg_4FImhmZ) 기록 누락 · 7:3 카운터(광고) 누락.
--   이 파일이 하는 일(멱등 — 두 번 실행해도 같다):
--     1) sns_logs_source_check 를 'flyer' 를 포함한 6종으로 다시 건다
--     2) source 컬럼 주석 갱신
--   적용: Supabase SQL 1회 실행(카드 밖 운영 1회 — 멱등).
--   되돌리기(코드 없음 — 제약만):
--     alter table public.sns_logs drop constraint if exists sns_logs_source_check;
--     alter table public.sns_logs add constraint sns_logs_source_check
--       check (source in ('routine','followup','test','manual','p2_upload'));
--     -- (되돌리면 전단지 기록 INSERT 가 다시 HTTP 400 으로 실패한다 · 게시 자체는 그대로)
--   실행 뒤 확인(읽기):
--     select pg_get_constraintdef(oid) from pg_constraint where conname = 'sns_logs_source_check';
--     -- CHECK ((source = ANY (ARRAY['routine'::text, 'followup'::text, 'test'::text, 'manual'::text, 'p2_upload'::text, 'flyer'::text])))
-- ============================================================================

alter table public.sns_logs drop constraint if exists sns_logs_source_check;
alter table public.sns_logs
  add constraint sns_logs_source_check
  check (source in ('routine','followup','test','manual','p2_upload','flyer'));

comment on column public.sns_logs.source is
  'SNS 기록 출처 — routine(10:00·16:00 루틴) · followup(홍보 후속) · test(시험) · manual(수동) · p2_upload(업로드 흐름 고정댓글 기록 · 2026-12-26) · flyer(전단지 제휴 Threads 전용 기록 · kind=ad · 7:3 카운터 포함 · 2026-12-29 SG)';
