-- 📣 홍보팀 SNS·댓글 자동화(#057d42d9) 로그 테이블 + 10:00/16:00 홍보 루틴 서버 슬롯 연결 — 2026-12-19

create table if not exists public.sns_logs (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  source text not null default 'routine' check (source in ('routine','followup','test','manual')),
  slot_key text not null default '',
  channel text not null default '',
  platform text not null default 'threads' check (platform in ('threads','instagram','youtube')),
  kind text not null default 'daily' check (kind in ('daily','ad','pinned_comment')),
  topic text not null default '',
  body text not null default '',
  link_url text not null default '',
  link_status integer,
  link_ok boolean,
  status text not null default 'draft' check (status in ('draft','posted','failed')),
  posted_url text not null default '',
  evidence jsonb not null default '{}'::jsonb
);

comment on table public.sns_logs is
  '홍보팀 SNS·댓글 자동화(#057d42d9) 실행 이력 — 생성한 초안 본문·링크 점검 결과·상태(draft/posted/failed). 외부 자동 게시는 하지 않는다.';

create index if not exists sns_logs_created_idx on public.sns_logs (created_at desc);
create index if not exists sns_logs_channel_idx on public.sns_logs (channel, kind);

alter table public.sns_logs enable row level security;

drop policy if exists sns_logs_representative_read on public.sns_logs;
create policy sns_logs_representative_read on public.sns_logs
  for select to authenticated using (public.is_representative());

drop policy if exists sns_logs_representative_write on public.sns_logs;
create policy sns_logs_representative_write on public.sns_logs
  for all to authenticated using (public.is_representative()) with check (public.is_representative());

revoke all on public.sns_logs from anon, authenticated;
grant select, insert, update on public.sns_logs to authenticated;
grant select, insert, update, delete on public.sns_logs to service_role;

-- 10:00·16:00 홍보 루틴(promo-1000 / promo-1600)을 서버 러너가 실행하도록 handler 연결
update public.schedule_plan
   set detail = coalesce(detail, '{}'::jsonb) || '{"runner":"server","handler":"promo"}'::jsonb,
       updated_at = now()
 where slot_key in ('promo-1000', 'promo-1600');
