-- 모아 직접 소싱 연결을 위한 commerce_products 테이블 컬럼 추가
-- 2026-12-19 대표님 지시에 따라 추가 (모아 #d483a023·마크 #459fe269 합의)

ALTER TABLE public.commerce_products ADD COLUMN IF NOT EXISTS sourcing_evidence jsonb NOT NULL DEFAULT '{}'::jsonb;
COMMENT ON COLUMN public.commerce_products.sourcing_evidence IS '모아 직접 소싱 근거(네이버·아이템스카우트·1688/도매매·환율) JSON';
