-- ============================================================================
-- 🏷️ 채널 표시명 정리 — '가끔,상추' → '오늘의 한 장' (2026-12-25 OHJ · 별도 SQL 카드)
--   배경: 2026-12-24 채널 리뉴얼(가끔,상추 → 오늘의 한 장) 뒤에도 DB 함수 2곳이 옛 이름을 되돌려 만들었다.
--     · public.schedule_emergency — 긴급 편성 시 p_channel_name 이 비면 case 문이 '가끔,상추' 로 채워
--       tasks 제목·schedule_plan 제목·detail.channel_name 이 옛 이름으로 생성됨(코드 L68).
--     · app_private.yt_channels() — 채널 목록의 name/handle 이 '가끔,상추' / '@가끔상추' (코드 L3).
--       댓글 봇·트래픽 집계가 이 name 을 그대로 화면·알림에 쓴다.
--   변경: 두 함수의 표시 이름·핸들만 교체 — 내부 채널 키 'gakkeum'·채널 ID·그 밖의 로직은 한 글자도 안 바꾼다.
--     · schedule_emergency: when 'gakkeum' then '가끔,상추' → '오늘의 한 장'
--     · yt_channels: ('gakkeum', '가끔,상추', '@가끔상추', 'UC4cqE3L9TfqJet5bYw94_Pg', 1)
--                 → ('gakkeum', '오늘의 한 장', '@오늘의_한장', 'UC4cqE3L9TfqJet5bYw94_Pg', 1)
--   근거: 두 함수 본문은 2026-12-25 06:0x KST 라이브 DB pg_get_functiondef 실측 그대로(줄바꿈·주석 포함) ·
--         그 밖의 변경 0. 유튜브 핸들 @오늘의_한장 은 2026-12-25 00:30 채널 설정 점검에서 실제 변경 확인.
--   적용: Supabase SQL 1회 실행(멱등 — create or replace). 실행은 카드 밖 운영 1회.
--   되돌리기: sql/2026-12-20_1700_week_edit_v2.sql 의 schedule_emergency · 008_traffic_cron_phases.sql 의
--             yt_channels 정의 재실행(옛 이름).
--   확인(읽기): select pg_get_functiondef(p.oid) ~ '오늘의 한 장' as ok
--               from pg_proc p join pg_namespace n on n.oid = p.pronamespace
--               where n.nspname in ('public','app_private') and p.proname in ('schedule_emergency','yt_channels');
--               → 2행 모두 true · '가끔,상추' 검색 0건
-- ============================================================================

CREATE OR REPLACE FUNCTION public.schedule_emergency(p_date date, p_start_min smallint, p_channel text, p_channel_name text, p_topic text, p_memo text DEFAULT ''::text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  v_topic text := btrim(coalesce(p_topic, ''));
  v_memo text := btrim(coalesce(p_memo, ''));
  v_channel text := btrim(coalesce(p_channel, ''));
  v_channel_name text := btrim(coalesce(p_channel_name, ''));
  v_hour integer;
  v_dow smallint;
  v_end smallint;
  v_n integer := 1;
  v_key text;
  v_task uuid;
  v_link text := '';
  v_time text;
  v_title_task text;
  v_title_slot text;
  v_sep text;
  v_today date := (now() at time zone 'Asia/Seoul')::date;
  v_current_time smallint := (extract(hour from (now() at time zone 'Asia/Seoul')) * 60 + extract(minute from (now() at time zone 'Asia/Seoul')))::smallint;
  v_conflict record;
begin
  if not public.is_representative() then
    raise exception '대표 계정만 사용할 수 있습니다' using errcode = '42501';
  end if;
  if p_date is null then
    raise exception '날짜가 필요합니다' using errcode = '22023';
  end if;
  if p_start_min is null or p_start_min < 0 or p_start_min > 1380 then
    raise exception '시작 시각은 00:00~23:00 사이여야 합니다' using errcode = '22023';
  end if;
  -- 과거 날짜 금지 / 오늘은 지금 + 30분 이후 시각만 허용 (이동 RPC와 동일)
  if p_date < v_today then
    raise exception '과거 날짜는 긴급 편성할 수 없습니다' using errcode = '22023';
  end if;
  if p_date = v_today and p_start_min < v_current_time + 30 then
    raise exception '오늘은 지금부터 30분 이후 시각으로만 긴급 편성할 수 있습니다' using errcode = '22023';
  end if;
  -- 30분 충돌 검사 (이동 RPC와 동일: 공개·제작·긴급제작 슬롯과 시작 시각 ±30분)
  select into v_conflict p.title, p.start_min
  from public.schedule_plan p
  where p.enabled
    and (p.once_date is null or p.once_date = p_date)
    and extract(isodow from p_date)::smallint = any(p.weekdays)
    and not (p_date = any(coalesce(p.skip_dates,'{}'::date[])))
    and not (p.kind = 'publish' and coalesce(p.end_min, p.start_min) = p.start_min)
    and (p.kind = 'publish' or p.category in ('제작','긴급제작','공개'))
    and abs(p.start_min - p_start_min) < 30
  limit 1;
  if found then
    raise exception '시간 충돌: % %시%분', v_conflict.title,
      lpad((v_conflict.start_min / 60)::text, 2, '0'), lpad((v_conflict.start_min % 60)::text, 2, '0')
      using errcode = '22023';
  end if;
  if v_channel not in ('gakkeum','vector','lighthouse','comma','nyunkkambbak','commafinds') then
    raise exception '알 수 없는 채널입니다: %', v_channel using errcode = '22023';
  end if;
  -- 빈 주제는 필수 채널(vector·lighthouse)만 차단 — 나머지 채널은 자동 주제·자동 소싱 채널
  if v_topic = '' and v_channel in ('vector','lighthouse') then
    raise exception '주제 또는 뉴스 링크를 입력해 주세요' using errcode = '22023';
  end if;
  if v_channel_name = '' then
    v_channel_name := case v_channel
      when 'gakkeum' then '오늘의 한 장'
      when 'vector' then '벡터 라이더 랩'
      when 'lighthouse' then '등대지기'
      when 'comma' then '쉼표의자리'
      when 'nyunkkambbak' then '눈깜빡'
      when 'commafinds' then '쉼표 직구템'
    end;
  end if;

  v_hour := p_start_min / 60;
  v_dow := extract(isodow from p_date)::smallint;
  v_end := least(p_start_min + 60, 1439)::smallint;
  v_time := lpad(v_hour::text, 2, '0') || ':' || lpad((p_start_min % 60)::text, 2, '0');
  if v_topic ~* '^https?://' then
    v_link := v_topic;
  end if;

  v_sep := case when v_topic = '' then '' else ' — ' end;
  v_title_task := left('[긴급 영상제작] ' || v_channel_name || v_sep || v_topic, 190);
  v_sep := case when v_topic = '' then '' else ' · ' end;
  v_title_slot := left('[긴급] ' || v_channel_name || v_sep || v_topic, 120);

  v_key := 'emg-' || to_char(p_date, 'YYYYMMDD') || '-' || lpad(v_hour::text, 2, '0') || '00';
  while exists (select 1 from public.schedule_plan as sp where sp.slot_key = v_key) loop
    v_n := v_n + 1;
    v_key := 'emg-' || to_char(p_date, 'YYYYMMDD') || '-' || lpad(v_hour::text, 2, '0') || '00-' || v_n;
  end loop;

  insert into public.tasks (title, description, status, assignee, created_by)
  values (
    v_title_task,
    '■ 긴급 편성 (주간 시간표 빈 슬롯에서 등록)' || E'\n'
      || '- 일시: ' || to_char(p_date, 'YYYY-MM-DD') || ' ' || v_time || '~'
      || lpad((v_end / 60)::text, 2, '0') || ':' || lpad((v_end % 60)::text, 2, '0') || E'\n'
      || '- 채널: ' || v_channel_name || ' (' || v_channel || ')' || E'\n'
      || '- 주제/뉴스 링크: ' || case when v_topic = '' then '(비움 — 자동 주제·자동 소싱)' else v_topic end || E'\n'
      || '- 한 줄 메모: ' || case when v_memo = '' then '(없음)' else v_memo end || E'\n'
      || '- 슬롯: ' || v_key,
    'pending', '루다', auth.uid()
  )
  returning id into v_task;

  insert into public.schedule_plan
    (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, category, assignee,
     action_name, grace_min, judged, sort_order, enabled, once_date)
  values (
    v_key, 'slot', 'work', array[v_dow], p_start_min, v_end,
    v_title_slot,
    jsonb_build_object(
      'emergency', true,
      'date', to_char(p_date, 'YYYY-MM-DD'),
      'channel', v_channel,
      'channel_name', v_channel_name,
      'topic', v_topic,
      'link', v_link,
      'memo', v_memo,
      'task_id', v_task::text,
      'runner', 'server',
      'handler', 'produce',
      'note', case when v_memo = '' then '긴급 편성' else '긴급 편성 · ' || v_memo end
    ),
    '긴급제작', '루다', '', 90, true, (1000 + v_hour)::smallint, true, p_date
  );

  return jsonb_build_object(
    'slot_key', v_key,
    'task_id', v_task::text,
    'run_date', to_char(p_date, 'YYYY-MM-DD'),
    'start_min', p_start_min,
    'end_min', v_end,
    'channel', v_channel,
    'channel_name', v_channel_name
  );
end;
$function$;

CREATE OR REPLACE FUNCTION app_private.yt_channels()
 RETURNS TABLE(key text, name text, handle text, channel_id text, ord integer)
 LANGUAGE sql
 IMMUTABLE
AS $function$
  values
    ('gakkeum',      '오늘의 한 장',      '@오늘의_한장',      'UC4cqE3L9TfqJet5bYw94_Pg', 1),
    ('vector',       '벡터 라이더 랩', '@VectorRider3',  'UCTicoh7kANjvtllDUFQTXPw', 2),
    ('lighthouse',   '등대지기',       '@등대지기-c4m',  'UC_wwkLHzkaAxx60A_gKkhWw', 3),
    ('comma',        '쉼표의자리',     '@쉼표의자리',     'UCf5tkvHC-PSgkOIvhtiQSZw', 4),
    ('nyunkkambbak', '눈깜빡',         '@눈깜빡',         'UCqHDTgeNBG0yiUHdeBJaFbQ', 5),
    ('commafinds',   '쉼표 직구템',    '@alzzajikgu',    'UCmbeAtkv7MmivSkjZ2QqJ6w', 6);
$function$;

