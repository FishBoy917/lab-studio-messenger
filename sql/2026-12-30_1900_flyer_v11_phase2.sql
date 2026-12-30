-- ============================================================================
-- 📌 전단지 캐비넷 + 자동화 4종 v1.1 — 2차 SQL-2 (2026-12-30 · 대표님 17:09 확정)
--
--   설계: reports/2026-12-30-전단지-캐비넷-v1.1-2차-설계서-v1.1.md §2 SQL-2
--   이 파일이 하는 일(멱등 — 두 번 실행해도 같다):
--     schedule_plan 전단지 슬롯 3행 추가 (기존 8개 슬롯 무변경 · where not exists):
--       · flyer-plan-0740   07:40~07:55 (460~475) grace 15  handler flyer_plan
--           — 지난 assigned_on 재배정/폐기 → 오늘 배분표 배정 (threads_a 2 · threads_b 2 · pinterest 2 · tistory 1 · naver 1 월·수·금) · 외부 게시 0
--           — 이 슬롯의 유예 종료 = 07:55 + 15 = 08:10
--       · flyer-feed-0815   08:15~08:25 (495~505) grace 10  handler flyer_pinterest
--           — Pinterest RSS 2.0 feed.xml 1커밋(허브 잠금 공유 → Pages 200) · pinterest 배정 0건이면 파일 쓰기 0 · 커밋 0
--           — ★ 시작 08:15 > flyer-plan-0740 유예 종료 08:10 — 배정 완료 뒤에만 피드가 돈다(순서 역전 차단 · 뮤즈 TASK-474 필수 보완 ①)
--       · tistory-1300      13:00~13:20 (780~800) grace 20  handler flyer_tistory
--           — 티스토리 1건 (집 서버 로컬 Chrome 프로필 · 정상 웹 에디터 그대로 · **비공개 저장** · 스위치 flyer.tistory_auto 없음=skipped)
--             · 로그인 세션 없음 → skipped(외부 게시 0) · 하루 1건
--     category '제휴' (#week 주간시간표 표시 대상 아님)
--     ※ 스위치 행(lab_settings)은 추가하지 않는다 — sns.daily_fill 없음(OFF) · flyer.cleanup 없음(dry-run) · flyer.tistory_auto 없음(OFF) 유지.
--
--   되돌리기 — 이 파일이 만든 행만 지운다(handler·시각까지 일치하는 행 한정 · 기존 슬롯 삭제 방지):
--     delete from public.schedule_plan
--      where (slot_key = 'flyer-plan-0740' and detail->>'handler' = 'flyer_plan' and start_min = 460 and end_min = 475)
--         or (slot_key = 'flyer-feed-0815' and detail->>'handler' = 'flyer_pinterest' and start_min = 495 and end_min = 505)
--         or (slot_key = 'tistory-1300'  and detail->>'handler' = 'flyer_tistory' and start_min = 780 and end_min = 800);
--   실행 뒤 확인(읽기 · 적용 보고에 결과 포함 — 뮤즈 TASK-474 필수 보완 ⑤):
--     select slot_key, start_min, end_min, grace_min, sort_order, enabled, category, detail->>'handler' as handler
--       from public.schedule_plan
--      where slot_key in ('flyer-plan-0740', 'flyer-feed-0815', 'tistory-1300')
--      order by start_min;
--     → 3행 모두 handler·start/end·enabled=true·category='제휴' 이고, 기존 flyer 슬롯 8행은 그대로인지 대조.
-- ============================================================================

-- ---------------------------------------------------------------- 1) flyer-plan-0740 — 하루 배분 (07:40)
insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category,
   assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates)
select 'flyer-plan-0740', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 460, 475,
       '전단지 하루 배분 (07:40 · Threads A2·B2 · Pinterest2 · Tistory1 · Naver 월수금)',
       '{"runner":"server","handler":"flyer_plan","note":"전단지 하루 배분 — 지난 assigned_on 미게시 행 배정 해제/폐기 → 오늘 배분표 배정(threads_a 2 · threads_b 2 · pinterest 2 · tistory 1 · naver 1 월·수·금) · 같은 날 같은 축 최대 2건 · mall 1건 · 외부 게시 0"}'::jsonb,
       '제휴', '루다', '', 15, true, 55, true, null, '{}'
where not exists (select 1 from public.schedule_plan where slot_key = 'flyer-plan-0740');

-- ---------------------------------------------------------------- 2) flyer-feed-0815 — Pinterest RSS feed.xml (08:15 · plan 유예 종료 08:10 뒤)
insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category,
   assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates)
select 'flyer-feed-0815', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 495, 505,
       '전단지 Pinterest RSS 피드 (08:15 · 배정 완료 뒤 · 배정 0건이면 변경 0)',
       '{"runner":"server","handler":"flyer_pinterest","note":"전단지 Pinterest RSS 피드 — 오늘 기준 최근 7일 pinterest 배정분(최대 14건)으로 feed.xml 1커밋(허브 잠금 공유 → Pages 200) · 배정 0건이면 파일 쓰기 0·커밋 0 · 08:15 시작(배정 슬롯 flyer-plan-0740 유예 종료 08:10 뒤) · RSS 연결은 로그인·claim 뒤"}'::jsonb,
       '제휴', '루다', '', 10, true, 56, true, null, '{}'
where not exists (select 1 from public.schedule_plan where slot_key = 'flyer-feed-0815');

-- ---------------------------------------------------------------- 3) tistory-1300 — 티스토리 1건 (13:00 · 집 서버 로컬 Chrome)
insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category,
   assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates)
select 'tistory-1300', 'slot', 'work', '{1,2,3,4,5,6,7}'::smallint[], 780, 800,
       '전단지 티스토리 1건 (13:00 · 집 서버 로컬 Chrome · 비공개 저장)',
       '{"runner":"server","handler":"flyer_tistory","note":"전단지 티스토리 — 오늘 tistory 배정 draft 1건 · 집 서버 로컬 Chrome 프로필(D:\\LabStudio\\chrome-tistory-profile) 정상 웹 에디터 자동 입력 → 비공개 저장 · 스위치 flyer.tistory_auto 없음=skipped(기본 OFF) · 로그인 세션 없음=skipped(외부 게시 0) · 하루 1건 · 비공식 API 0"}'::jsonb,
       '제휴', '루다', '', 20, true, 79, true, null, '{}'
where not exists (select 1 from public.schedule_plan where slot_key = 'tistory-1300');

-- ---------------------------------------------------------------- 확인(읽기)
-- select slot_key, start_min, end_min, grace_min, sort_order, enabled, category, detail->>'handler' as handler
--   from public.schedule_plan
--  where slot_key in ('flyer-plan-0740', 'flyer-feed-0815', 'tistory-1300')
--  order by start_min;
