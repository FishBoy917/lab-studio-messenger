alter table public.mp4_reviews drop constraint if exists mp4_reviews_status_check;
alter table public.mp4_reviews add constraint mp4_reviews_status_check check (status = any (array['pending','approved','hold','revision','discarded']));
