-- 📣 홍보팀 SNS 자동 게시 서버 이관 (#9db7cc80) — 2026-12-20

-- 오래된 draft 정리
update public.sns_logs set status='expired' 
where status='draft' and platform='threads' and created_at < now() - interval '1 day';

-- 인덱스 추가
create index if not exists sns_logs_status_idx on public.sns_logs(status, platform, created_at);

-- 상태 제약 조건 확장 (blocked·skipped·expired 허용)
alter table public.sns_logs drop constraint if exists sns_logs_status_check;
alter table public.sns_logs add constraint sns_logs_status_check check (status in ('draft','posted','failed','blocked','skipped','expired'));
