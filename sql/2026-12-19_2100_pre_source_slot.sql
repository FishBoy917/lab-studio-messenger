insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category, assignee, action_name, grace_min, judged, sort_order, enabled)
values
  ('pre-source-2100', 'slot', 'work', array[1,2,3,4,5,6,7]::smallint[], 1260, 1275,
   '사전 소싱↔제작회의 핑퐁 (최대 3R)', '{"runner":"server","handler":"pre_source"}'::jsonb,
   '제작', '루다', '🛒-사전-소싱-제작회의-핑퐁', 90, true, 105, true)
-- UPSERT: If slot already exists, update all fields with new values
on conflict (slot_key) do update set 
  kind = excluded.kind,               -- 작업 종류 (slot)
  layer = excluded.layer,             -- 작업 레이어 (work)
  weekdays = excluded.weekdays,        -- 적용 요일 (월~일)
  start_min = excluded.start_min,      -- 시작 시간 (1260 = 21:00)
  end_min = excluded.end_min,          -- 종료 시간 (1275 = 21:15)
  title = excluded.title,              -- 제목
  detail = excluded.detail,           -- 상세 설정 (runner/handler)
  category = excluded.category,        -- 카테고리 (제작)
  assignee = excluded.assignee,       -- 담당자 (루다)
  action_name = excluded.action_name,  -- 액션 이름 (이모지 포함)
  grace_min = excluded.grace_min,      -- 유예 시간 (90분)
  judged = excluded.judged,           -- 판정 여부 (true)
  sort_order = excluded.sort_order,    -- 정렬 순서 (105)
  enabled = excluded.enabled;         -- 활성화 여부 (true)
