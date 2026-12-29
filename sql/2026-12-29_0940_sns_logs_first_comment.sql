-- 🧵 Threads 본문 링크 0 → 첫 번째 자기 댓글(first_comment)에 추적 링크 + 대가성 고지 분리 (2026-12-29 TF)
-- 대표님 지시(2026-12-29 09:33 KST "싹다 수정.") — sns_logs.first_comment 컬럼 추가(기존 행은 빈 문자열).

alter table public.sns_logs add column if not exists first_comment text not null default '';

comment on column public.sns_logs.first_comment is
  'Threads 첫 번째 자기 댓글(reply_to_id=본문 media_id) 본문 — 추적·허브 링크 + 대가성 고지·#광고. 본문(body)에는 외부 링크 0개';
