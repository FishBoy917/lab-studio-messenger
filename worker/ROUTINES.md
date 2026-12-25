# 🗓️ 공통 루틴 러너 — 스케줄 레지스트리 체크인 (2026-12-18)

피클(Pickle) scheduled-actions 1순위 7종을 집 서버(K-AUTO-OFFICE)로 옮긴 구조입니다.
대표님 업무 흐름도: **① 스케줄표 읽기 → ② 실행 → ③ 자체 완료/누락 체크 → ④ 당일 필수 완결 → ⑤ W1 시간표·영상 제작 자동화로 연결**

## 구성

| 파일 | 역할 |
|---|---|
| `worker/mw_routines.py` | 공통 루틴 러너. `messenger_worker.py` 가 스레드로 시작(`start_loop(db)`), 20초 주기 |
| `worker/mw_routine_handlers.py` | 루틴별 작은 핸들러 8개 (`HANDLERS` 등록표) |
| `scripts/sync_partner_counts.py` | SNS 누적 게시 수(인자) → `public.channel_counts` (2026-12-25 IP — 등록 상품 수는 자체 허브 commerce_products 자동 집계) |
| `sql/2026-12-18_1900_schedule_routines.sql` | `schedule_plan` · `schedule_runs` · `get_schedule_week` · `push_schedule_run` + 시드 |

## 스케줄 레지스트리 (Supabase)

- `public.schedule_plan` — 주간 계획(템플릿) 42행. `detail.runner='server'` 인 슬롯만 서버 러너가 실행한다. `detail.handler` = 핸들러 이름.
- `public.schedule_runs` — 하루 실행 기록. `unique(slot_key, run_date, attempt=1)`.
  - `status`: `running`(🟡 시작) · `retry`(실패 후 재시도 대기) · `done`/`partial`(🟢) · `failed`(🔴) · `skipped`
  - `tries`(시도 횟수), `next_retry_at`, `note`, `link_url`, `evidence`(jsonb) — `evidence.manual` 에 수동 확인 항목
- `public.get_schedule_week(p_week_start date)` — 대표 계정 전용 주간 판정 RPC.
  - `done`/`partial`→`done`(🟢) · `running`/`retry`→`pending`(🟡) · `failed`→`failed`(🔴) · 기록 없음 → 시작 전 `planned`, 종료+유예 이내 `pending`, 지나면 `missed`
- `public.push_schedule_run(p_token_hash, ...)` — 외부(크론 등) 기록용 upsert RPC. `running` 허용.

## 러너 동작 (20초 주기)

1. 오늘(KST)·요일이 맞는 `detail.runner='server'` 슬롯을 읽는다.
2. 시작 시각(`start_min`)이 지났고 오늘 기록이 없으면 `schedule_runs` 를 `running`(🟡)으로 잡고 핸들러를 실행한다.
3. 성공 → `done`(🟢)/`partial`, 실패 → `retry`(5분 뒤, 최대 3회, `ROUTINE_RETRY_MIN`·`ROUTINE_MAX_TRIES`) → 다 실패하면 `failed`(🔴) + 메신저 경고(루다 이름).
4. **누락 복구**: 시작+유예(`end_min+grace_min`)가 지나도록 기록이 없으면 `⏰ [루틴 누락 복구]` 경고를 남기고 즉시 복구 실행한다.
5. **22:30 마감 점검**: 오늘 아직 🟢이 아닌 슬롯이 있으면 `⛔ [루틴 미완료]` 경고(슬롯당 1회, `evidence.alerted`).
6. 20분 넘게 `running` 인 행은 중단으로 보고 `retry`/`failed` 로 정리한다. 23:30 이후엔 새 복구 실행을 시작하지 않는다.

## 서버 러너 담당 슬롯 (13)

| 슬롯 | 시간 | 핸들러 | 하는 일 |
|---|---|---|---|
| night-ledger-0400 | 04:00 매일 | `ledger` | 6채널 2026년 공개 영상 YouTube API 실측 → D+3·300회 퇴출 판정·설정 점검·고정댓글 없음 → `workspace/routines/ledger-YYYY-MM-DD.json` |
| dawn-grok-0500 | 05:00 월수금일 | `grok` | 해외 AI·테크 RSS(HN·TechCrunch·Verge·MIT TR) 48시간 신규 → Gemini/Groq 요약 → `routines/grok-YYYY-MM-DD.md` |
| dash-0900/1400/2000 | 09:00·14:00·20:00 | `dashboard` | 최신 스냅샷 확인(45분↑ 밀리면 수집 요청) → `eval_summary` 3줄 패치 · IoT·제휴 신선도 점검 |
| news-0900/1300/1800 | 09:00·13:00·18:00 | `news` | Google News RSS → 키워드 필터·중복 제거 → 마크 뉴스 판독(JSON 선택) → 뮤즈 뉴스 자료 인계(`[MUSE_NEWS]`, `NEWS_HANDOFF_ENABLED=1`) · 긴급 시 메신저 알림 (전환기 옛 키 news-0915/2015 도 창 호환) |
| scout-1430 | 14:30 화·목·토 | `scout` | 키워드군 YouTube 검색(14일) → 상위 1~2편 Gemini 요약 → `workspace/mark-scout/scout-YYYY-MM-DD.md` |
| traffic-1930 | 19:30 | `traffic_ideas` | `public.tasks` 에 모아 '[일일 트래픽 개선안]' 지시 등록 → 폴러 조사 보고 → 완료 대기 |
| partner-2045 | 20:45 | `partner` | (2026-12-25 IP) 인포크 폐기로 비활성(enabled=false) · 부르면 skipped 반환 |
| report-2055 | 20:55 | `traffic_report` | 오늘 스냅샷 첫/마지막 비교 + channel_counts 집계 → `routines/traffic-report-YYYY-MM-DD.json` |
| shop23-produce-1030 | 10:30 매일 | `shop23` | 등대·벡터 상품 쇼츠 — `[쇼핑쇼츠] <채널명> — <주제>` pending 1건 → A1 제작(제작회의·마크 검수) → `mp4_reviews` pending(대표 승인) → 승인 뒤 `mw_upload` 가 23:00 빈 슬롯(`publish-2300-shop`, 하루 1편 · `next_shop23_publish_at`)에 publishAt 예약 |

## 새 루틴 추가하는 법

1. `mw_routine_handlers.py` 에 `def handle_xxx(ctx) -> {"status","note","link","evidence"}` 를 만들고 `HANDLERS["xxx"]=handle_xxx` 등록.
2. `schedule_plan` 에 슬롯을 INSERT + `detail = detail || '{"runner":"server","handler":"xxx"}'`, `judged=true`.
3. 커밋 → 워커 재기동. 끝.

## 서버에서 못 하는 부분 (수동/피클 몫 — `evidence.manual`)

- YouTube Studio 비공개 전환 · 노션 관리대장/TASK-012/TASK-039 갱신(노션 토큰 없음)
- 쿠팡 파트너스·알리 어필리에이트 관리자 로그인 수치(클릭·수익)
- 고정댓글 게시(대표 승인 필요)

## 수동 점검

```
python worker\mw_routines.py --once                    # 한 바퀴만
python worker\mw_routines.py --slot night-ledger-0400 --dry   # 기록 없이 핸들러만
python worker\mw_routines.py --slot partner-2045      # 지금 바로 실행(오늘 기록에 남음)
```
