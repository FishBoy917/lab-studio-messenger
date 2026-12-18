-- 2026-12-19: P2 모바일 영상 호환 보강 — mp4-reviews 버킷에 썸네일(poster) 이미지 허용
--   기존 allowed_mime_types = ['video/mp4'] 라 JPEG 업로드가 400 으로 막혔음(실측).
--   mw_a1_producer.py 가 1초 프레임 JPEG 를 <mp4-reviews>/<id8>-...-thumb.jpg 로 올리고 mp4_reviews.thumb_url 에 넣는다.
update storage.buckets
   set allowed_mime_types = array['video/mp4', 'image/jpeg', 'image/png']
 where id = 'mp4-reviews';

-- 확인 (적용 후):
-- select id, allowed_mime_types from storage.buckets where id = 'mp4-reviews';
