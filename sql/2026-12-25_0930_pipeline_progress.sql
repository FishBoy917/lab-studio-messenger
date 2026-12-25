-- ============================================================================
-- 📋 [PG] 관제실 「진행현황」 탭 — 9단계 진행 조회(get_pipeline_progress) + Realtime 발행 추가
--   2026-12-25 · 루다 (handoff 📋-관제실-진행현황-탭-9단계-실시간-갱신-의뢰서-합의)
--
--   목적
--   1) public.pipeline_tracking(SHP-18) · public.mp4_reviews 를 Realtime 발행 대상에 추가한다 —
--      진행현황 탭이 단계가 바뀔 때마다 화면을 다시 그릴 수 있게 한다(구독이 안 되면 30초 폴백 조회로 계속 갱신).
--   2) public.get_pipeline_progress(p_limit int) — 진행현황 화면 1회 조회용 RPC.
--      mp4_reviews(최근 N건 · 폐기 제외) + pipeline_tracking(단계별 기록)을 한 번에 "꼭 필요한 필드만" jsonb 로 돌려준다.
--      meta 전체(대본·이미지 목록 등 수 KB)를 브라우저로 내려보내지 않는다(Egress 절감 · 2026-12-25 감사).
--
--   적용 순서: SHP-18 `sql/2026-12-25_0730_pipeline_tracking.sql` 반영 뒤 1회 실행(멱등 — if not exists · create or replace).
--   되돌리기: drop function if exists public.get_pipeline_progress(int);
--            alter publication supabase_realtime drop table public.mp4_reviews;
--            alter publication supabase_realtime drop table public.pipeline_tracking;
--   실행 뒤 확인(완료 조건 3가지 · 모두 읽기 전용):
--     (1) 발행 목록에 2표가 들어갔는가 —
--         select tablename from pg_publication_tables
--          where pubname = 'supabase_realtime' and tablename in ('mp4_reviews', 'pipeline_tracking');   -- 2행
--     (2) 대표 계정(authenticated · is_representative) 으로 이 RPC 가 tracking 행까지 돌려주는가 —
--         관제실 「📋 진행현황」 탭을 대표 계정으로 열어 카드가 뜨고, 쇼핑 카드(쉼표의자리 · 쉼표 직구템)의
--         ④ 제휴 링크 · ⑤ 업로드 배지를 누르면 근거가 보이는지(서버 로그: POST /rest/v1/rpc/get_pipeline_progress 200).
--         SQL 편집기에서 함수만 단독 호출하지 않는다 — 편집기는 소유자 역할이라 RLS 를 우회한다.
--     (3) anon 은 거부되는가 — publishable(anon) 키로 같은 RPC 를 부르면 401/403(permission denied).
--     (덤) 함수 정의: select proname, pg_get_function_arguments(oid) from pg_proc where proname = 'get_pipeline_progress';
--
--   경계: p_limit 이 null 이어도 coalesce(p_limit, 24) 뒤 1~60 으로 잘라 최대 60행이다(전체 행 반환 없음).
--        정렬은 created_at desc, 최근 24건은 mp4_reviews(폐기 제외) 기준이며 tracking 은 그 행들에 속한 것만 읽는다.
-- ============================================================================

-- 1) Realtime 발행 대상 — pipeline_tracking · mp4_reviews ------------------
do $$
declare t text;
begin
  foreach t in array array['pipeline_tracking', 'mp4_reviews']
  loop
    if not exists (
      select 1 from pg_publication_tables
      where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = t
    ) then
      execute format('alter publication supabase_realtime add table public.%I', t);
    end if;
  end loop;
end
$$;

-- 2) 진행현황 1회 조회 RPC — 꼭 필요한 필드만 --------------------------------
create or replace function public.get_pipeline_progress(p_limit int default 24)
returns jsonb
language sql
stable
security invoker
set search_path = public
as $$
  with base as (
    select r.id, r.channel, r.title, coalesce(r.status, '') as status,
           coalesce(r.mark_overall, '') as mark_overall,
           left(coalesce(r.mark_summary, ''), 200) as mark_summary,
           coalesce(r.revision_round, 0) as revision_round,
           coalesce(r.upload_status, '') as upload_status,
           coalesce(r.upload_video_id, '') as upload_video_id,
           coalesce(r.upload_url, '') as upload_url,
           coalesce(r.video_url, '') as video_url,
           r.uploaded_at, r.reviewed_at, r.created_at,
           coalesce(r.meta->>'publish_at', '') as publish_at,
           coalesce(r.meta->>'pinned_status', '') as pinned_status,
           coalesce(r.meta->>'pinned_at', '') as pinned_at,
           coalesce(r.meta->>'pinned_due_at', '') as pinned_due_at,
           lower(coalesce(r.meta->>'pinned_pending', '')) in ('true', 't', '1', 'yes') as pinned_pending,
           left(coalesce(r.meta->>'pinned_error', ''), 200) as pinned_error,
           coalesce(r.meta->>'comment_id', '') as comment_id,
           (coalesce(r.meta->'cabinet'->>'page_id', '') <> '') as cabinet,
           coalesce(r.meta->'cabinet'->>'used_at', '') as cab_used_at,
           coalesce(r.meta->>'link', '') as link,
           left(case when jsonb_typeof(r.meta->'topic') = 'string' then coalesce(r.meta->>'topic', '') else '' end, 120) as topic,
           (coalesce(r.meta->>'script_text', '') <> '') as has_script,
           left(coalesce(r.meta->>'upload_error', ''), 200) as upload_error
      from public.mp4_reviews r
     where r.status <> 'discarded'
     order by r.created_at desc
     limit greatest(1, least(coalesce(p_limit, 24), 60))
  ),
  tr as (
    select t.mp4_review_id, t.stage, t.platform, t.ok,
           coalesce(t.evidence_url, '') as evidence_url,
           t.evidence_at,
           coalesce(t.detail->>'note', '') as note,
           coalesce(t.detail->>'status', '') as status,
           coalesce(t.detail->>'due', '') as due,
           left(coalesce(t.detail->>'error', ''), 200) as error,
           coalesce(t.detail->>'method', '') as method
      from public.pipeline_tracking t
     where t.mp4_review_id in (select id from base)
  )
  select jsonb_build_object(
    'generated_at', now(),
    'items', coalesce(jsonb_agg(item order by created_at desc), '[]'::jsonb)
  )
  from (
    select b.created_at,
      jsonb_build_object(
        'id', b.id,
        'channel', b.channel,
        'title', b.title,
        'status', b.status,
        'mark_overall', b.mark_overall,
        'mark_summary', b.mark_summary,
        'revision_round', b.revision_round,
        'upload_status', b.upload_status,
        'upload_video_id', b.upload_video_id,
        'upload_url', b.upload_url,
        'video_url', b.video_url,
        'uploaded_at', b.uploaded_at,
        'reviewed_at', b.reviewed_at,
        'created_at', b.created_at,
        'publish_at', b.publish_at,
        'pinned_status', b.pinned_status,
        'pinned_at', b.pinned_at,
        'pinned_due_at', b.pinned_due_at,
        'pinned_pending', b.pinned_pending,
        'pinned_error', b.pinned_error,
        'comment_id', b.comment_id,
        'cabinet', b.cabinet,
        'cab_used_at', b.cab_used_at,
        'link', b.link,
        'topic', b.topic,
        'has_script', b.has_script,
        'upload_error', b.upload_error,
        'tracking', coalesce((
          select jsonb_agg(jsonb_build_object(
                   'stage', tr.stage, 'platform', tr.platform, 'ok', tr.ok,
                   'url', tr.evidence_url, 'at', tr.evidence_at,
                   'note', tr.note, 'status', tr.status, 'due', tr.due,
                   'error', tr.error, 'method', tr.method
                 ) order by tr.stage, tr.platform)
          from tr where tr.mp4_review_id = b.id), '[]'::jsonb)
      ) as item
    from base b
  ) s;
$$;

comment on function public.get_pipeline_progress(int) is
  '관제실 진행현황 탭 1회 조회 — 최근 mp4_reviews(폐기 제외 · p_limit 1~60) + pipeline_tracking 단계 기록을 꼭 필요한 필드만 jsonb 로 돌려준다(2026-12-25).';

revoke all on function public.get_pipeline_progress(int) from public, anon;
grant execute on function public.get_pipeline_progress(int) to authenticated;
