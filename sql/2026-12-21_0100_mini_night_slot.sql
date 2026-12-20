-- 2026-12-21 🌙 구글 미니 22:30 심야 볼륨 40% 자동 전환 슬롯
--   layer='life' → #week(get_schedule_week)에서는 빠지고, 서버 루틴(mw_routines)이 매일 22:30 실행한다.
--   detail.no_deadline_alert=true → 22:30 미완료 경고(_deadline_sweep) 대상에서 제외.
insert into public.schedule_plan
  (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category,
   assignee, action_name, grace_min, judged, sort_order, enabled, once_date)
values
  ('mini-night-2230', 'slot', 'life', '{1,2,3,4,5,6,7}'::smallint[], 1350, 1360,
   '🌙 구글 미니 심야 볼륨 40% 자동 전환',
   '{"runner":"server","handler":"mini_night","no_deadline_alert":true,"note":"야간 잠금 전 심야 볼륨 40% 자동 조정"}'::jsonb,
   'IoT', '루다', '', 20, true, 9000, true, null)
on conflict (slot_key) do update set
  kind = excluded.kind, layer = excluded.layer, weekdays = excluded.weekdays,
  start_min = excluded.start_min, end_min = excluded.end_min, title = excluded.title,
  detail = excluded.detail, category = excluded.category, grace_min = excluded.grace_min,
  sort_order = excluded.sort_order, enabled = true, once_date = null, updated_at = now();
