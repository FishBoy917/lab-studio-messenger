-- ============================================================================
-- 📌 유튜브 고정댓글 기록 — public.sns_logs.source CHECK 에 'p2_upload' 추가 (2026-12-26 PIN·SNSLOG)
--
--   배경: worker/mw_upload.py post_due_pinned_comments() 가 고정댓글 게시 직후
--         public.sns_logs 에 1행(source='p2_upload' · platform='youtube' · kind='pinned_comment' · status='posted')을
--         남기는데, sns_logs.source CHECK 는 ('routine','followup','test','manual') 4종뿐이라
--         매번 HTTP 400 → WARN "sns_logs 고정댓글 기록 실패" (2026-12-24 08:03 ~ 2026-12-26 03:31 · 14건).
--   이 파일이 하는 일(멱등 — 두 번 실행해도 같다):
--     1) sns_logs_source_check 를 'p2_upload' 를 포함한 5종으로 다시 건다
--     2) source 컬럼 주석 추가
--   적용: Supabase SQL 1회 실행(카드 밖 운영 1회 — 멱등).
--         ⚠ 배포 순서: worker/mw_pipeline_track.py 카드(P2U-1) 적용·재기동 뒤에 실행한다.
--           (SQL 을 먼저 실행하면 다음 고정댓글 기록부터 sns_logs 에 platform='youtube' 행이 생기고
--            옛 mw_pipeline_track 이 그것을 SNS 3번째 플랫폼 행으로 잡는다.)
--   되돌리기(mw_upload 코드는 그대로 — 되돌릴 코드 없음):
--     delete from public.sns_logs where source = 'p2_upload';
--     alter table public.sns_logs drop constraint if exists sns_logs_source_check;
--     alter table public.sns_logs add constraint sns_logs_source_check
--       check (source in ('routine','followup','test','manual'));
--     -- (되돌리면 다시 HTTP 400 WARN 이 나지만 고정댓글 게시·핀은 그대로 동작한다)
--   실행 뒤 확인(읽기):
--     select pg_get_constraintdef(oid) from pg_constraint where conname = 'sns_logs_source_check';
--     -- CHECK ((source = ANY (ARRAY['routine'::text, 'followup'::text, 'test'::text, 'manual'::text, 'p2_upload'::text])))
-- ============================================================================

alter table public.sns_logs drop constraint if exists sns_logs_source_check;
alter table public.sns_logs
  add constraint sns_logs_source_check
  check (source in ('routine','followup','test','manual','p2_upload'));

comment on column public.sns_logs.source is
  'SNS 기록 출처 — routine(10:00·16:00 루틴) · followup(홍보 후속) · test(시험) · manual(수동) · p2_upload(업로드 흐름 고정댓글 기록 · 2026-12-26)';
