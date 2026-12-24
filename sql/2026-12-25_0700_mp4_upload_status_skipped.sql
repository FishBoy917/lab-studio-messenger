-- ============================================================================
-- ⛔ mp4_reviews.upload_status CHECK 에 'skipped' 추가 (2026-12-25 SHP · 별도 SQL 카드)
--   배경: 2026-12-25 06:11 CRNK 피클볼 세트(32f2d67e) 가 비제휴 링크로 업로드 안전 중단됐는데
--     mw_a1_followup._run_approved 가 upload_status='skipped' 를 기록하려다 CHECK 제약 위반(HTTP 400)으로 실패 →
--     중단 사유가 DB에 남지 않고 실패처럼 뭉개졌다.
--   변경: mp4_reviews_upload_status_check 허용 값에 'skipped' 추가(멱등 · drop 후 재생성).
--   라이브 실측(2026-12-25 06:4x KST):
--     CHECK ((upload_status = ANY (ARRAY[''::text, 'dry_run'::text, 'uploaded'::text, 'failed'::text])))
--   적용: Supabase SQL 1회 실행. 실행은 카드 밖 운영 1회.
--   되돌리기:
--     update public.mp4_reviews set upload_status = '' where upload_status = 'skipped';
--     alter table public.mp4_reviews drop constraint if exists mp4_reviews_upload_status_check;
--     alter table public.mp4_reviews add constraint mp4_reviews_upload_status_check
--       check (upload_status in ('', 'dry_run', 'uploaded', 'failed'));
--   확인(읽기):
--     select pg_get_constraintdef(oid) like '%skipped%' as ok from pg_constraint
--      where conrelid = 'public.mp4_reviews'::regclass and conname = 'mp4_reviews_upload_status_check';
--     → true
-- ============================================================================

alter table public.mp4_reviews drop constraint if exists mp4_reviews_upload_status_check;
alter table public.mp4_reviews add constraint mp4_reviews_upload_status_check
  check (upload_status in ('', 'dry_run', 'uploaded', 'failed', 'skipped'));

comment on column public.mp4_reviews.upload_status is
  '업로드 결과: ''''(미시도) | dry_run | uploaded | failed | skipped(수익화 링크 가드·제휴 링크 미확인 등 안전 중단)';
