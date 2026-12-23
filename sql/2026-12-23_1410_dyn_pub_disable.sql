-- ============================================================================
-- 📅 dyn-pub-* 공개 표시 행 비활성 — 시간표 '#week'는 '영상제작 건'·'홍보 건'만 (2026-12-23)
--   배경: 대표님 13:54 지시 "영상제작 시간 건, 홍보 시간 건 으로 정리 해주세요"
--         worker/mw_upload.py _dyn_row() 가 업로드 뒤 dyn-pub(공개 표시)·dyn-promo(홍보) 두 행을 만들고,
--         dyn-pub 은 kind='slot'·길이 0·judged=false·실행 기록 없음 → 시간표에 '14:17 눈깜빡' 세 번째 줄로 보임.
--         B1(dyn-pub 생성 중단) 뒤 기존 행을 enabled=false 로 끈다.
--   대상: slot_key like 'dyn-pub-%' & category='공개' & detail->>'role'='publish' & enabled
--         실측 2행(2026-12-23 14:05 KST): dyn-pub-b3bcdbba(12:00) · dyn-pub-7b21da3b(14:17)
--         ※ SQL 반영~워커 재기동 사이(gap) 구 워커가 새 dyn-pub 행을 만들면 그만큼 늘어난다. §6-4
--         ※ 워커 재기동 뒤 한 번 더 실행해도 안전(멱등 — enabled=false 행은 안 건드림)
--   되돌리기: 파일 끝 주석
-- ============================================================================

-- 0) 실행 전 대상 확인 — update 와 같은 조건. 기대 2행(상단 실측). 0행이면 이미 정리됨.
select slot_key, kind, category, start_min, end_min, once_date, enabled, detail->>'role' as role
  from public.schedule_plan
 where slot_key like 'dyn-pub-%'
   and category = '공개'
   and coalesce(detail->>'role', '') = 'publish'
   and enabled
 order by once_date, slot_key;

begin;

update public.schedule_plan
   set enabled = false, updated_at = now()
 where slot_key like 'dyn-pub-%'
   and category = '공개'
   and coalesce(detail->>'role', '') = 'publish'
   and enabled;

commit;

-- 1) 반영 확인 — 0행이어야 한다
select count(*) as dyn_pub_enabled_left
  from public.schedule_plan
 where slot_key like 'dyn-pub-%'
   and category = '공개'
   and coalesce(detail->>'role', '') = 'publish'
   and enabled;

-- 2) 공개 카테고리 enabled 행 — 0행이어야 한다(시간표에 '공개' 줄 없음 · 옛 publish-* 6행은 원래 enabled=false)
select slot_key, kind, enabled
  from public.schedule_plan
 where category = '공개' and enabled
 order by slot_key;

-- 되돌리기(필요할 때만 — gap 행이 늘면 그 행도 함께):
-- update public.schedule_plan set enabled = true, updated_at = now()
--  where slot_key in ('dyn-pub-b3bcdbba','dyn-pub-7b21da3b');
