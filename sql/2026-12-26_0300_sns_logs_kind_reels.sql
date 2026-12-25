-- ============================================================================
-- 📸 쇼핑 2채널 Instagram 릴스 게시 기록 — public.sns_logs.kind CHECK 에 'reels' 추가 (2026-12-26 IR)
--
--   배경: sns_logs.kind CHECK 는 ('daily','ad','pinned_comment') 3종뿐이라
--         Instagram 릴스 게시 기록(platform='instagram' · kind='reels')을 넣을 수 없다.
--         (platform CHECK 에는 이미 'instagram' 이 있다 — 2026-12-19 sns_logs 스키마)
--   이 파일이 하는 일(멱등 — 두 번 실행해도 같다):
--     1) sns_logs_kind_check 를 'reels' 를 포함한 4종으로 다시 건다
--     2) kind 컬럼 주석 갱신
--   적용: Supabase SQL 1회 실행(카드 밖 운영 1회 — 멱등). 배포 순서: 이 SQL 먼저 실행해도 안전하다
--         (구 워커는 kind='reels' 를 쓰지 않는다 · 새 워커는 SNS_REELS_ENABLED=1 전에는 쓰지 않는다).
--   되돌리기(코드 되돌리기 + SNS_REELS_ENABLED=0 뒤):
--     delete from public.sns_logs where kind = 'reels';
--     alter table public.sns_logs drop constraint if exists sns_logs_kind_check;
--     alter table public.sns_logs add constraint sns_logs_kind_check
--       check (kind in ('daily','ad','pinned_comment'));
--   실행 뒤 확인(읽기):
--     select pg_get_constraintdef(oid) from pg_constraint where conname = 'sns_logs_kind_check';
--     -- CHECK ((kind = ANY (ARRAY['daily'::text, 'ad'::text, 'pinned_comment'::text, 'reels'::text])))
-- ============================================================================

alter table public.sns_logs drop constraint if exists sns_logs_kind_check;
alter table public.sns_logs
  add constraint sns_logs_kind_check
  check (kind in ('daily','ad','pinned_comment','reels'));

comment on column public.sns_logs.kind is
  'SNS 기록 유형 — daily(일상) · ad(광고) · pinned_comment(유튜브 고정댓글) · reels(쇼핑 2채널 Instagram 릴스 · 2026-12-26 IR)';
