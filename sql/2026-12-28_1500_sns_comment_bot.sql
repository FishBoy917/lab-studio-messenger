-- ============================================================================
-- 💬 Threads·Instagram 댓글 봇 — public.sns_comment_bot (처리 댓글 기록·중복 방지)
-- 2026-12-28 · Lab Studio (Meta 공식 API 댓글 봇 MCM)
-- 배경: 댓글 봇(worker/mw_comment_meta.py)이 60분마다 우리 게시물(Threads @comma.seat·@alzzajikgu,
--       Instagram 2계정) 댓글을 읽어 자동 답글/보류 알림/무시를 판정하고, 같은 댓글에 두 번 답하지
--       않도록 comment_id UNIQUE 로 기록한다. 기존 public.yt_comment_bot 은 손대지 않는다.
-- 범위: 새 표 1개 + 인덱스 3개 + RLS(대표 읽기 전용) + 권한(service_role 전체, authenticated select).
-- 여러 번 실행해도 안전(if not exists / drop policy if exists).
-- ============================================================================
create table if not exists public.sns_comment_bot (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  platform text not null check (platform in ('threads', 'instagram')),
  account text not null,                        -- Meta 계정 키: comma(쉼표의자리) · commafinds(쉼표 직구템)
  handle text not null default '',              -- 계정 핸들: comma.seat · alzzajikgu
  comment_id text not null,                    -- 댓글 ID (같은 댓글 스레드 1회 · (platform, comment_id) UNIQUE 로 중복 0)
  media_id text not null default '',            -- 우리 게시물 ID
  media_permalink text not null default '',
  media_text text not null default '',          -- 게시물 원문(앞 1000자) — 분류 근거
  author_name text not null default '',         -- 댓글 작성자 username (같은 사용자 하루 1회 판정)
  comment_text text not null default '',
  commented_at timestamptz,
  verdict text not null default 'pending' check (verdict in ('pending','auto','hold','spam','skip')),
  reason text not null default '',
  status text not null default 'new' check (status in ('new','replied','held','skipped','failed')),
  reply_text text not null default '',
  reply_id text not null default '',            -- 게시된 답글 ID
  attempts int not null default 0,
  error text not null default '',
  llm_used_at timestamptz,                      -- LLM 분류를 실제로 한 시각(하루 60건 상한)
  notified_at timestamptz,                      -- held 알림(루다) 전송 시각
  replied_at timestamptz,
  constraint sns_comment_bot_platform_comment_uniq unique (platform, comment_id)
);
create index if not exists sns_comment_bot_account_idx on public.sns_comment_bot (account, replied_at desc);
create index if not exists sns_comment_bot_status_idx on public.sns_comment_bot (status, created_at desc);
create index if not exists sns_comment_bot_llm_idx on public.sns_comment_bot (llm_used_at);


alter table public.sns_comment_bot enable row level security;
drop policy if exists sns_comment_bot_representative_read on public.sns_comment_bot;
create policy sns_comment_bot_representative_read on public.sns_comment_bot
  for select to authenticated using (public.is_representative());
revoke all on public.sns_comment_bot from anon, authenticated;
grant select on public.sns_comment_bot to authenticated;
grant select, insert, update, delete on public.sns_comment_bot to service_role;
