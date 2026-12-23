-- ============================================================================
-- 📰 news-* 이슈 패스 기록 되돌리기 — status 'done' → 'skipped' (완료 카운터 0) (2026-12-23 · v3.1)
--   배경: 대표님 13:56 지시 "이슈 건에 대하여 영상 제작이 안되고 패스 하면 완료 카운터 0 으로 해주세요"
--         B2(handle_news 패스 → status 'skipped') 이전 실행분은 제작 대기열 등록 0건(passed=0)인데도
--         status='done' 으로 남아 완료 1·완료율에 잡혀 있다.
--   대상(= B2 판정 기준 '제작 대기열 등록 0건'과 같게, run_date >= '2026-12-21' 하한):
--     slot_key like 'news-%' & run_date >= '2026-12-21' & status='done' 그리고
--       (a) evidence ? 'selected' AND coalesce(evidence->>'selected','') = ''      ← 신형: 선정·등록 0건
--       (b) NOT (evidence ? 'selected') AND coalesce(evidence->>'new','') = '0'    ← 조기 반환(수집 0건·필터 뒤 0건)
--     실측 4행(2026-12-23 14:05 KST · 모두 (a)):
--       news-0915 · news-1300 · news-2015 (2026-12-21) · news-1300 (2026-12-23)
--     ※ (b) 해당 행은 현재 0행 — gap 구간에 구 워커가 남긴 조기 반환 done 행까지 재실행 1회로 잡힌다.
--     ※ run_date 하한으로 12-18~12-20 옛 형식(selected 키 없음)은 제외 — 건드리지 않음
--     ※ 워커 재기동 뒤 한 번 더 실행해도 안전(멱등 — status='done' 조건)
--   되돌리기: 파일 끝 주석
-- ============================================================================

-- 0) 실행 전 대상 확인 — update 와 같은 조건. 기대 4행.
select slot_key, run_date, status,
       coalesce(evidence->>'selected', '<키 없음>') as selected,
       coalesce(evidence->>'new', '') as new,
       left(note, 60) as note
  from public.schedule_runs
 where slot_key like 'news-%'
   and run_date >= '2026-12-21'::date
   and status = 'done'
   and (
         (evidence ? 'selected' and coalesce(evidence->>'selected', '') = '')
      or (not (evidence ? 'selected') and coalesce(evidence->>'new', '') = '0')
   )
 order by run_date, slot_key;

begin;

update public.schedule_runs
   set status = 'skipped', updated_at = now()
 where slot_key like 'news-%'
   and run_date >= '2026-12-21'::date
   and status = 'done'
   and (
         (evidence ? 'selected' and coalesce(evidence->>'selected', '') = '')
      or (not (evidence ? 'selected') and coalesce(evidence->>'new', '') = '0')
   );

commit;

-- 1) 반영 확인 — 0행이어야 한다 (같은 조건)
select count(*) as news_done_pass_left
  from public.schedule_runs
 where slot_key like 'news-%'
   and run_date >= '2026-12-21'::date
   and status = 'done'
   and (
         (evidence ? 'selected' and coalesce(evidence->>'selected', '') = '')
      or (not (evidence ? 'selected') and coalesce(evidence->>'new', '') = '0')
   );

-- 2) 이번 주 news-* 목록 — 패스 4행은 skipped, 폴백으로 제작 대기열 등록된 행(12-22 2행·12-23 news-0915)은 done 유지
select slot_key, run_date, status,
       coalesce(evidence->>'selected', '<키 없음>') as selected,
       coalesce(evidence->>'new', '') as new
  from public.schedule_runs
 where slot_key like 'news-%' and run_date >= '2026-12-21'
 order by run_date, slot_key;

-- 되돌리기(필요할 때만 — 14:05 실측 4행 · gap 행이 늘면 그 행도 함께):
-- update public.schedule_runs set status = 'done', updated_at = now()
--  where slot_key like 'news-%' and (run_date, slot_key) in
--        (('2026-12-21','news-0915'),('2026-12-21','news-1300'),('2026-12-21','news-2015'),('2026-12-23','news-1300'));
