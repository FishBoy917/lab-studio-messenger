-- ============================================================================
-- 🧾 쇼핑 2채널 업로드·후속 단계 '실제 완료' 기록 — public.pipeline_tracking (2026-12-25 SHP · 별도 SQL 카드)
--   배경(대표님 지시 2026-12-25 06:38): "집 서버에게만 맡기지 말고 실제로 했는지 기록으로 관리해 줘요. 노션이던 드라이브 시트 이던"
--   목적: 단계별 성공 증거(URL·ID·시각·O/X)를 DB 에 남기고, worker/mw_pipeline_track.py 가 Notion 추적 DB 로 동기화한다.
--   단계(stage) 7종: affiliate_link(제휴 링크) · youtube_upload(유튜브 업로드) · schedule_publish(예약 공개) ·
--                    pinned_comment(고정댓글) · hub_register(자체 허브 등록) · inpock(인포크) · sns(SNS 게시)
--   키: (mp4_review_id, stage, platform) — 같은 영상·단계·플랫폼은 1행을 upsert(재확인 때마다 최신 증거로 갱신).
--   적용: Supabase SQL 1회 실행. 실행은 카드 밖 운영 1회(멱등 — if not exists).
--   되돌리기: drop table if exists public.pipeline_tracking;
--   확인(읽기):
--     select stage, count(*) filter (where ok) as ok_cnt, count(*) filter (where not ok) as x_cnt
--       from public.pipeline_tracking group by stage order by stage;
-- ============================================================================

create table if not exists public.pipeline_tracking (
  id              uuid primary key default gen_random_uuid(),
  mp4_review_id   uuid,                                     -- mp4_reviews.id (원본 검수·승인 행)
  channel         text not null default '',                 -- comma | commafinds
  title           text not null default '',                 -- 영상 제목
  video_id        text not null default '',                 -- 유튜브 영상 ID (업로드 후)
  video_url       text not null default '',                 -- https://www.youtube.com/shorts/<video_id>
  stage           text not null
                  check (stage in ('affiliate_link','youtube_upload','schedule_publish','pinned_comment','hub_register','inpock','sns')),
  platform        text not null default '',                 -- sns: threads | instagram | youtube / 그 밖 단계는 ''
  ok              boolean not null default false,           -- true=O(실제 성공 증거 확인) · false=X(미완료·차단·실패)
  evidence_url    text not null default '',                 -- 증거 URL (제휴 링크·영상 URL·고정댓글 영상 URL·허브 URL·인포크 페이지·SNS 글 URL)
  evidence_id     text not null default '',                 -- 증거 ID (영상 ID·댓글 ID·허브 slug·인포크 링크 키·sns_logs.id)
  evidence_at     timestamptz,                              -- 증거 시각 (업로드·예약 공개·댓글 게시·SNS 게시 시각)
  detail          jsonb not null default '{}'::jsonb,       -- 보조 내역(사유·상태·method 등)
  notion_page_id  text not null default '',                 -- 노션 추적 DB 에 만든 행 id (동기화 완료 표시)
  notion_synced_at timestamptz,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  constraint pipeline_tracking_key unique (mp4_review_id, stage, platform)
);

comment on table public.pipeline_tracking is
  '쇼핑 2채널(쉼표의자리·쉼표 직구템) 업로드·후속 단계의 실제 완료 기록. mw_pipeline_track.reconcile 이 실측 증거(meta·commerce_products·channel_counts·sns_logs)로 O/X 를 채우고, sync_notion 이 노션 추적 DB 로 옮긴다.';

create index if not exists pipeline_tracking_review_idx on public.pipeline_tracking (mp4_review_id);
create index if not exists pipeline_tracking_unsynced_idx on public.pipeline_tracking (updated_at)
  where coalesce(notion_page_id, '') = '';
create index if not exists pipeline_tracking_stage_idx on public.pipeline_tracking (stage, ok);

alter table public.pipeline_tracking enable row level security;

drop policy if exists pipeline_tracking_representative_read on public.pipeline_tracking;
create policy pipeline_tracking_representative_read on public.pipeline_tracking
  for select to authenticated using (public.is_representative());

revoke all on public.pipeline_tracking from anon, authenticated;
grant select on public.pipeline_tracking to authenticated;
grant all on public.pipeline_tracking to service_role;
