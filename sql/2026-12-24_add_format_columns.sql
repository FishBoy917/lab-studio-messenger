-- ============================================================================
-- 🎬 눈깜빡 쇼츠(S)·롱폼(L) 구분 — mp4_reviews.format · video_ledger.format (2026-12-24)
--   대표님 확정(2026-12-24 04:36 KST): 쇼츠(S) / 롱폼(L) 구분 배지
--   값: 'shorts' | 'longform' (기본 'shorts' — 기존 행 백필 불필요)
--   적용: Supabase SQL 1회 실행(멱등 — if not exists)
-- ============================================================================

alter table public.mp4_reviews
  add column if not exists format text not null default 'shorts'
  check (format in ('shorts', 'longform'));

alter table public.video_ledger
  add column if not exists format text not null default 'shorts'
  check (format in ('shorts', 'longform'));

comment on column public.mp4_reviews.format is
  '영상 형식 — shorts=쇼츠(S) · longform=롱폼(L). 기본값 shorts (2026-12-24)';
comment on column public.video_ledger.format is
  '영상 형식 — shorts=쇼츠(S) · longform=롱폼(L). 기본값 shorts (2026-12-24)';

-- 확인(읽기): select column_name, column_default from information_schema.columns
--   where table_schema='public' and table_name in ('mp4_reviews','video_ledger') and column_name='format';
-- 되돌리기(비권장): alter table public.mp4_reviews drop column if exists format;
