-- ============================================================================
-- 💬 유튜브 댓글 봇 RF-1 — public.yt_comment_bot.comment_id (대댓글 후보 중복 방지)
-- 2027-01-01 · Lab Studio (눈깜빡 놓친 답글 게시 + 댓글봇 대댓글 누락 소패치 RF-1)
--
-- 배경: 댓글 봇(mw_comment_bot.tick_comment_bot)은 각 스레드의 topLevelComment 만 후보로 보고 replies 는
--       '우리 채널 답글 유무(has_own)' 계산에만 썼다. 그래서 고정댓글(우리 채널) 스레드 아래 시청자 질문,
--       이미 최상위 행이 있는 스레드의 새 대댓글이 후보로 올라오지 못했다.
--       (2026-12-31 실측: 눈깜빡 GLbkmhdwWLs 고정댓글 스레드 UgziiM6baNA8UDqttSd4AaABAg 아래
--        @ginalyntampus6317 질문 UgziiM6baNA8UDqttSd4AaABAg.AexNQh-sGiOAf14t0l_R44 누락)
--
-- 이 파일이 하는 일(멱등 — 두 번 실행해도 같다):
--   1) public.yt_comment_bot.comment_id 컬럼 추가 (후보 댓글 자체의 ID · 최상위 댓글이면 thread_id 와 같다)
--   2) 기존 행 backfill — RF 이전에는 최상위 댓글 행만 있었으므로 comment_id = thread_id
--   3) thread_id UNIQUE 제약 → '최상위 행 전용 부분 유니크(yt_comment_bot_top_uidx)' 로 교체
--      (한 스레드에 최상위 행 1개 + 대댓글 후보 행 여러 개가 공존할 수 있게)
--   4) comment_id 부분 유니크(yt_comment_bot_comment_id_uidx) — 같은 댓글은 두 번 등록되지 않는다
--
-- 적용: Supabase SQL 1회 실행. ※ SQL-1 실행·컬럼/인덱스 확인 전에는 RF-2 코드를 라이브하지 않는다
--       (RF-2 는 comment_id 로 insert 하고 on conflict do nothing — 부분 유니크 인덱스가 없으면 중복 방지가 없다).
-- 되돌리기:
--   delete from public.yt_comment_bot where comment_id <> thread_id;
--   drop index if exists public.yt_comment_bot_comment_id_uidx;
--   drop index if exists public.yt_comment_bot_top_uidx;
--   alter table public.yt_comment_bot add constraint yt_comment_bot_thread_id_key unique (thread_id);
--   alter table public.yt_comment_bot drop column if exists comment_id;
-- 실행 뒤 확인(읽기):
--   select count(*) filter (where comment_id = thread_id) as top_rows,
--          count(*) filter (where comment_id <> thread_id) as reply_rows from public.yt_comment_bot;
--   select indexname from pg_indexes where schemaname='public' and tablename='yt_comment_bot'
--     order by indexname;   -- yt_comment_bot_top_uidx · yt_comment_bot_comment_id_uidx 있어야 함
-- ============================================================================

-- 1) comment_id 컬럼 (기본 빈 문자열 — NOT NULL)
alter table public.yt_comment_bot add column if not exists comment_id text not null default '';

-- 2) 기존 행 backfill — RF 이전 행은 최상위 댓글뿐이므로 comment_id = thread_id
--    ※ 멱등 가드: comment_id = '' 인 행만 대상 → 재실행해도 대댓글 행(comment_id <> thread_id)은 절대 덮지 않는다.
--    ※ 이 파일의 모든 문장은 가드가 있다: add column if not exists · drop constraint if exists · create unique index if not exists.
update public.yt_comment_bot set comment_id = thread_id where comment_id = '';

-- 3) 최상위 댓글 행: 한 스레드에 1개 (기존 thread_id UNIQUE 와 같은 보장을 부분 유니크로 유지)
alter table public.yt_comment_bot drop constraint if exists yt_comment_bot_thread_id_key;
create unique index if not exists yt_comment_bot_top_uidx
  on public.yt_comment_bot (thread_id) where comment_id = thread_id;

-- 4) 후보 댓글 ID 중복 방지(최상위 = thread_id · 대댓글 = replies[].id)
create unique index if not exists yt_comment_bot_comment_id_uidx
  on public.yt_comment_bot (comment_id) where comment_id <> '';

comment on column public.yt_comment_bot.comment_id is
  'RF-1 2027-01-01 — 후보 댓글 자체의 ID(최상위 댓글이면 thread_id 와 같고, 대댓글이면 replies[].id). comment_id 중복 등록 금지 · 최상위 행은 스레드당 1개';
comment on index public.yt_comment_bot_top_uidx is
  'RF-1 2027-01-01 — 최상위 댓글 행은 스레드(thread_id)당 1개(기존 thread_id UNIQUE 제약을 부분 유니크로 교체)';
comment on index public.yt_comment_bot_comment_id_uidx is
  'RF-1 2027-01-01 — 후보 댓글 comment_id 중복 방지(최상위=thread_id · 대댓글=replies[].id)';
