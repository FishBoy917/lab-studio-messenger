-- ============================================================================
-- 🔔 [SB] 피클 반복 방송 3종 집 서버 이관 — SmartThings 토큰 보관 칸 추가
--   2026-12-25 · 루다 (handoff 📋-피클-반복-방송-3종-집-서버-이관-의뢰서-합의)
--
--   목적
--   - 피클이 매일 07:45 SmartThings 24시간 토큰을 새로 발급한다.
--     그 토큰을 이 칸에 써넣으면 집 서버 워커(worker/mw_speaker_broadcast.py)가
--     5분마다 읽어 worker/.env 의 SMARTTHINGS_API_TOKEN 에 자동 반영한다(값은 로그·화면·메신저에 남기지 않는다).
--   - app_private 스키마는 anon·authenticated 에게 권한이 없다(Management API = postgres 전용).
--     토큰 원문은 public 스키마 어디에도 저장하지 않는다.
--
--   적용 순서: 아무 때나 1회 실행(멱등 — if not exists). 다른 카드(SB-2 등)보다 먼저 실행하면 좋다.
--   되돌리기: alter table app_private.settings drop column if exists smartthings_api_token;
--   실행 뒤 확인(완료 조건 3가지 · 모두 읽기 전용):
--     (1) 컬럼이 생겼는가 —
--         select column_name from information_schema.columns
--          where table_schema = 'app_private' and table_name = 'settings' and column_name = 'smartthings_api_token';  -- 1행
--     (2) 07:45 갱신 단계가 토큰을 썼는가(전체 토큰이 아니라 앞 8자만 확인) —
--         select left(coalesce(smartthings_api_token, ''), 8) as p8 from app_private.settings where singleton = true;  -- 8자
--     (3) anon·authenticated 는 이 칸을 못 읽는가(기존 app_private.settings 권한 그대로) —
--         select grantee, privilege_type from information_schema.role_table_grants
--          where table_schema = 'app_private' and table_name = 'settings' and grantee in ('anon', 'authenticated');  -- 0행
-- ============================================================================

alter table app_private.settings add column if not exists smartthings_api_token text;

comment on column app_private.settings.smartthings_api_token is
  'SmartThings 24시간 토큰 — 매일 07:45 피클 갱신 → 집 서버 워커(mw_speaker_broadcast)가 읽어 worker/.env 에 반영 (2026-12-25 SB-1)';
