-- ============================================================================
-- 📋 [PH] 관제실 「진행현황」 탭 — 조회 대상을 쇼핑 2채널(comma · commafinds)로 한정
--   2026-12-25 · 루다 (handoff 📋-진행현황-일자-필터-crnk-허브-매칭-소패치-합의)
--
--   목적
--   대표님 지시(2026-12-25 11:15 KST): "대상이 쇼핑 채널이면 될듯.. 비쇼핑 채널 입/출고 비활성화로 보이는데..
--   아이에 조회 안되게 처리하면 좋겠네요"
--   → get_pipeline_progress(p_limit int) 가 mp4_reviews 를 쇼핑 2채널(comma · commafinds)만 돌려주게 바꾼다.
--     기존 PG-1 함수는 폐기(discarded)만 빼고 모든 채널을 돌려줬다. 비쇼핑 4채널
--     (lighthouse · vector · gakkeum · nyunkkambbak)은 조회 시점에 빠지므로 응답 크기(Egress)도 줄어든다.
--     단계 기록(pipeline_tracking)은 그 쇼핑 행에 속한 것만 읽는다(기존 그대로).
--
--   적용 순서: PG-1 `sql/2026-12-25_0930_pipeline_progress.sql` 실행 뒤 1회 실행(멱등 — create or replace).
--   되돌리기: `sql/2026-12-25_0930_pipeline_progress.sql` 의 "2) 진행현황 1회 조회 RPC" 블록을 다시 실행하면
--            쇼핑 채널 필터만 없는 전 채널 함수로 돌아간다(권한·발행 설정은 그대로).
--   실행 뒤 확인(완료 조건 2가지):
--     (1) 관제실 「📋 진행현황」 탭을 대표 계정으로 열면 쇼핑 2채널(쉼표의자리 · 쉼표 직구템) 카드만 뜨고
--         뉴스·기타 4채널 카드(등대지기 · 벡터 라이더 랩 · 오늘의 한 장 · 눈깜빡)는 보이지 않는다
--         (서버 로그: POST /rest/v1/rpc/get_pipeline_progress 200). SQL 편집기는 소유자 역할이라 RLS 를
--         우회하므로 편집기에서 함수만 단독 호출해 판정하지 않는다.
--     (2) anon 은 그대로 거부되는가 — publishable(anon) 키로 같은 RPC 를 부르면 401/403(permission denied).
--     (덤) 함수 정의: select proname, pg_get_function_arguments(oid) from pg_proc where proname = 'get_pipeline_progress';
--
--   경계: p_limit 이 null 이어도 coalesce(p_limit, 24) 뒤 1~60 으로 잘라 최대 60행이다(전체 행 반환 없음).
--        정렬은 created_at desc, 최근 24건은 mp4_reviews(폐기 제외 · 쇼핑 2채널) 기준이며 tracking 은 그 행들에 속한 것만 읽는다.
-- ============================================================================

-- 진행현황 1회 조회 RPC — 쇼핑 2채널만 · 꼭 필요한 필드만 ----------------------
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
       and r.channel in ('comma', 'commafinds')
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
  '관제실 진행현황 탭 1회 조회 — 쇼핑 2채널(comma·commafinds) 최근 mp4_reviews(폐기 제외 · p_limit 1~60) + pipeline_tracking 단계 기록을 꼭 필요한 필드만 jsonb 로 돌려준다(2026-12-25 PH).';

revoke all on function public.get_pipeline_progress(int) from public, anon;
grant execute on function public.get_pipeline_progress(int) to authenticated;
