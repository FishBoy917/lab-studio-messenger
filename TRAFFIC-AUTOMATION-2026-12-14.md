# 📊 30분 자동 트래픽 갱신 (2026-12-14 구축)

대표님 요청: "미니PC 전에도 즉각적인 트래픽을 보고 싶다" → **GitHub Actions 없이 Supabase 안에서** 30분마다 YouTube Data API v3 로 5채널 통계를 받아 `traffic_snapshots` 에 새 행을 쌓는다. 비용 0원.

## 왜 GitHub Actions 가 아닌가

- Pickle 의 GitHub 연결 토큰이 Actions/Secrets 쓰기 권한이 없어(HTTP 403) 저장소 시크릿 등록·수동 실행이 불가.
- 브라우저 폼으로도 저장된 시크릿 값을 넣을 수 없음(시크릿 입력칸이 textarea, 도구는 키패드 입력만 지원).
- 그래서 **대표님이 키를 붙여넣지 않아도 되는 길**로 바꿨다: 키는 Supabase Vault(`youtube_traffic_sync`)에만 있고, 스케줄은 DB 안에서 돈다.
- `.github/workflows/youtube-traffic-sync.yml` + `scripts/sync_youtube_traffic.py` 는 **꺼 둔 예비 수단**으로 남겨 둔다(나중에 GitHub 권한이 열리면 시크릿 2개만 넣고 켜면 됨).

## 구성

| 파일 | 내용 |
|---|---|
| `008_traffic_cron_phases.sql` | pg_cron·pg_net 설치, 3단계 수집 함수, 스케줄 |
| `006_traffic_read.sql` | `get_latest_traffic_payload()` — 푸시 토큰으로 최신 payload 읽기(수동 도구용) |
| Supabase Vault | `youtube_traffic_sync` = YouTube Data API v3 키(평문 테이블에 두지 않음) |

### 3단계 파이프라인 (pg_net 이 비동기라서)

| 단계 | 스케줄 | 하는 일 |
|---|---|---|
| `yt_start_batch()` | `*/30 * * * *` | `channels.list` 1회 + `playlistItems.list` 5회를 던지고 요청 id 저장 |
| `yt_collect()` → `yt_step_videos()` | `* * * * *` | 응답이 온 배치를 이어받아 `videos.list` 1회를 던짐 |
| `yt_collect()` → `yt_finish_batch()` | `* * * * *` (같은 tick 앞단계) | 영상 응답으로 payload 생성 → `traffic_snapshots` insert |

- 수집 tick 은 HTTP 를 하지 않을 때 조회 2번뿐 → 부담 없음. **할당량은 시작 단계에서만 소모(7 units/회, 하루 48회 ≈ 336 units, 무료 10,000 units).**
- 배치는 `app_private.yt_sync_batch`/`yt_sync_request` 에 남고 2일 뒤 정리된다. 실패는 `phase = -1` + `error` 로 기록되고 다음 30분에 다시 시도한다.

## 화면에 보이는 값의 뜻

- `channels[].videos[]` 는 **쇼츠 최대 3편(D+7) + 롱폼 최대 2편(D+15)** — 2026-12-14 개편(`012_traffic_tracking_5videos.sql`).
  길이 180초 이하면 쇼츠, 그보다 길면 롱폼으로 나누고(라이브·예약 제외) 최신순으로 고른다. 기간 안에 한 편도 없으면 최근 1편을 `fallback:true` 로 남긴다.
  조회 합계 증감은 '지금 추적 중인 영상'만으로 센다(같은 영상 증가분 + 새 영상 조회수) — 목록에서 빠진 영상 때문에 조회가 줄어든 것처럼 보이지 않게.
- `partners`(인포크·쿠팡·알리)는 API 로 받을 수 없어 **직전 스냅샷 값을 그대로 이어받는다**. 실제 수치가 바뀌면 수동 스냅샷(`scripts/traffic_push.py`)이나 SQL 로 넣어 주면 다음 자동 수집이 그 값을 이어받는다.
- `eval_summary` 3줄(상승·주의·진행)은 숫자로 자동 작성. 확정 제휴 수익이 0원이면 그 사실을, 오늘 공개한 영상이 30회 미만이면 '1시간 관찰'을 적는다.

## 운영

```sql
-- 지금 한 번 돌려 보기 (스케줄을 기다리지 않고)
select app_private.yt_start_batch();     -- 요청 던짐(7 units)
-- 1~2분 뒤 자동으로 yt_collect() 가 마무리한다

-- 상태 확인
select batch_id, started_at, phase, error, snapshot_id
from app_private.yt_sync_batch order by started_at desc limit 5;

-- 스케줄 확인/중지
select jobid, jobname, schedule, active from cron.job;
select cron.unschedule('youtube-traffic-start');
select cron.unschedule('youtube-traffic-collect');
```

- 키 교체: `select vault.update_secret((select id from vault.secrets where name='youtube_traffic_sync'), '<새 키>', 'youtube_traffic_sync');` (또는 GCP 콘솔에서 키 재발급 후 같은 SQL)
- GCP 프로젝트 `lucky-wonder-478905-u2` / 키 이름 `youtube-traffic-sync` (API 제한 = YouTube Data API v3 만)
