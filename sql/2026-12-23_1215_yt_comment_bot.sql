-- ============================================================================
-- 💬 유튜브 6채널 댓글 봇 — public.yt_comment_bot (처리 스레드 기록·중복 방지)
-- 2026-12-23 · Lab Studio (댓글 봇 C1~C5 직렬 1/5)
-- 배경: 댓글 봇(C3 worker/mw_comment_bot.py)이 1시간마다 6채널 시청자 댓글을 읽어
--       자동 답글/보류 알림/무시를 판정하고, 같은 스레드에 두 번 답하지 않도록 기록한다.
-- 범위: 새 표 1개 + 인덱스 3개 + RLS(대표 읽기 전용) + 권한(service_role 전체, authenticated select).
-- 여러 번 실행해도 안전(if not exists / drop policy if exists).
-- ============================================================================
create table if not exists public.yt_comment_bot (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  channel text not null,
  video_id text not null default '',
  video_title text not null default '',
  thread_id text not null unique,              -- 최상위 댓글 ID (commentThreads.id = topLevelComment.id)
  author_channel_id text not null default '',
  author_name text not null default '',
  comment_text text not null default '',
  commented_at timestamptz,
  verdict text not null default 'pending' check (verdict in ('pending','auto','hold','spam','skip')),
  reason text not null default '',
  status text not null default 'new' check (status in ('new','replied','held','skipped','failed')),
  reply_text text not null default '',
  reply_comment_id text not null default '',
  attempts int not null default 0,
  error text not null default '',
  llm_used_at timestamptz,                    -- LLM 분류를 실제로 한 시각(하루 60건 상한 = llm_used_at 오늘 KST 행 수)
  notified_at timestamptz,
  replied_at timestamptz
);
create index if not exists yt_comment_bot_llm_idx on public.yt_comment_bot (llm_used_at);
create index if not exists yt_comment_bot_channel_idx on public.yt_comment_bot (channel, created_at desc);
create index if not exists yt_comment_bot_status_idx on public.yt_comment_bot (status, created_at desc);

-- Ensure representative check function exists
do $$
begin
  if not exists (select 1 from pg_proc where proname = 'is_representative' and pronamespace = 'public'::regnamespace) then
    raise notice 'Function public.is_representative() does not exist, creating stub';
    execute 'create or replace function public.is_representative() returns boolean language sql as $$
      select coalesce(auth.jwt() ->> ''email'' in (
        ''ruda@labstudio.com'',
        ''rogi@labstudio.com'', 
        ''cody@labstudio.com''
      ), false)
    $$';
  end if;
end
$$;

alter table public.yt_comment_bot enable row level security;
drop policy if exists yt_comment_bot_representative_read on public.yt_comment_bot;
create policy yt_comment_bot_representative_read on public.yt_comment_bot
  for select to authenticated using (public.is_representative());
revoke all on public.yt_comment_bot from anon, authenticated;
grant select on public.yt_comment_bot to authenticated;
grant select, insert, update, delete on public.yt_comment_bot to service_role;
