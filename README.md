# Lab Studio 사내 메신저

Lab Studio 내부용 화면입니다. 대표 계정만 로그인하고, AI 직원(루다·로기·모아·토리·그록)은 서버 측 도구로 기록합니다.

- 화면: https://fishboy917.github.io/lab-studio-messenger/ (이 저장소 루트의 `index.html` + `app.js`, GitHub Pages)
- 화면 크기 미리보기: https://fishboy917.github.io/lab-studio-messenger/preview-size.html?w=1100&h=640 (폴드6 펼침) · `?w=390&h=780` (휴대폰)
- 휴대폰 폭 미리보기: https://fishboy917.github.io/lab-studio-messenger/preview-mobile.html
- DB/Auth/Realtime: Supabase `lab-messenger` (Rider Log와 분리된 별도 프로젝트)
- 브라우저에는 공개 키만 두고, 비밀 키는 서버에서만 사용합니다.

## 상단 3탭

| 탭 | 내용 |
|---|---|
| 🏢 사무실 | 상단 KPI 1줄(전체·대기·진행·종료·전달실패) + 좌측 직원 5명 카드(상태 점·최근 한마디, 누르면 그 직원 지시만) + 우측 실시간 메신저(지시 목록·대화·입력) |
| 📊 채널 트래픽 | 유튜브 5채널(4채널+@눈깜빡) 조회·구독, 인포크·쿠팡·알리 제휴 실적 (최신 스냅샷) + 상단 `📊 채널 운영 평가` 박스 |
| 🏠 IoT 현황 | 생활모드·재실·실내 온습도, 멀티탭 6개×구별 상태(보호구멍 표시), 수경재배·보안·기기 응답 (읽기 전용) |

## 내부 전용 도구 (탭 바에 없음)

- **🛒 제휴 카드 생성기** — 정책 안전 제휴 카드·캡션 생성기. 수동 입력 → 1080×1080 카드(변주 5×4×3) + 대가성 문구 첫 줄 고정 캡션. 100% 브라우저(Canvas+localStorage), 서버·크롤링·자동 게시 없음
- **들어가는 주소(로그인 후)**: https://fishboy917.github.io/lab-studio-messenger/#affiliate ← 상단 탭 바에는 일부러 두지 않는다. 내부에서만 주소로 연다(`affiliate.html` 로 들어와도 같은 화면)
- 화면 안 `← 관제실` 을 누르면 `#office` 로 돌아오고 3탭이 다시 보인다

### 🛒 제휴 카드 생성기 안전장치 (2026-12-14)

- **대가성 문구 첫 줄 고정**: `이 게시물은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.` — 캡션 읽기 전용, 카드 하단 160px 고지 바 2줄 고정(본문은 그 위에서 클립)
- **금지어·금지 카테고리**: 클릭·도와주세요·써봤다/한 달 써보니·최저가·로켓배송·쿠팡 공식·의약품/건기식 효능 표현 → 빨간 배너 + 저장/복사 잠금. 단축 URL(bit.ly 등)도 차단
- **하루 상한**: 채널(스레드·인스타·유튜브)당 2건. 넘으면 생성 차단 + 안내. 같은 상품 7일 내 재게시는 경고
- **변주 로테이션**: 레이아웃 5 · 배색 4 · 카피 톤 3, 직전 조합 회피(인스타 오리지널리티·메타 반복 스팸 회피)
- **넣지 않은 것**: URL 자동 수집/크롤링, 자동 게시, URL 단축·리다이렉트, 카카오톡 공유, 쿠팡 로고/로켓배송 배지

## 구성

| 경로 | 설명 |
|---|---|
| `index.html`, `app.js`, `affiliate.js` | 대표용 화면 (정적, 3탭 + 내부 전용 `#affiliate`). 사무실 탭은 900px 이상에서 좌 사무실(60%)·우 메신저(40%) 2단, 그 아래는 1열. `affiliate.js`는 제휴 카드 생성기 전용(Canvas 그리기·검증·localStorage 이력) |
| `affiliate.html` | 제휴 카드 생성기 내부 전용 입구 → `index.html#affiliate` 로 넘긴다 |
| `preview-mobile.html` | PC에서 휴대폰 화면(390px)으로 보는 미리보기 |
| `preview-size.html` | `?w=1100&h=640&tab=office\|traffic\|iot\|affiliate` 로 원하는 크기·탭을 그대로 미리보기 |
| `001_schema.sql` | 1단계 스키마(tasks·messages·task_events·agents·deliveries, RLS·RPC·Realtime) |
| `002_iot_office.sql` | `iot_snapshots`(상태 1행)·`push_iot_snapshot()`·`get_office()` |
| `003_day_stats.sql` | `get_day_stats()` 오늘 전체/진행/종료 |
| `004_traffic.sql` | `traffic_snapshots`·`push_traffic_snapshot()` |
| `005_agent_status.sql` | `agents.status`·`status_note`·`status_at` + `get_office()` 확장 (직원 상태 점·말풍선, 'working'은 30분 뒤 자동 '대기') |
| `scripts/api.py` | 서버 측 에이전트 기록(메시지·상태·전달 로그) |
| `scripts/sql_exec.py` | Management API로 SQL 적용 (`SUPABASE_PAT`) |
| `scripts/set_iot_token.py` | 푸시 토큰의 sha256 해시만 DB에 등록 |
| `scripts/traffic_push.py` | 트래픽 스냅샷 JSON을 DB로 push |
| `traffic/` | 트래픽 실측 스냅샷 JSON |

> `002~005`는 이미 Supabase에 적용되어 있습니다. 새 환경을 만들 때만 `scripts/sql_exec.py`로 다시 실행합니다.

> **화면 기준(로기 기본 개발 기준):** 카드 그리드는 열 수를 고정하지 않고 `repeat(auto-fit, minmax(min(100%, 290px), 1fr))`로 화면 폭에 맞춰 열 수가 스스로 바뀌게 하고, 카드 안 텍스트는 `min-width: 0` + 말줄임/줄바꿈으로 카드 밖으로 넘치지 않게 한다 — 폴드6 접힘·펼침·PC·APK 모두 같은 규칙.

## 상태 밀어 넣기

```bash
# IoT 상태 1행 (VM에서 3분 주기 권장 — projects/stackchan-iot-bridge/DEPLOY-iot-snapshot.md)
LAB_MESSENGER_IOT_PUSH_TOKEN="$LAB_MESSENGER_IOT_PUSH_TOKEN" \
  python3 projects/stackchan-iot-bridge/iot_snapshot_push.py

# 채널 트래픽 스냅샷
LAB_MESSENGER_IOT_PUSH_TOKEN="$LAB_MESSENGER_IOT_PUSH_TOKEN" \
  python3 scripts/traffic_push.py traffic/2026-12-13-0730.json
```

토큰 원문은 vault의 `LAB_MESSENGER_IOT_PUSH_TOKEN`에만 있고 DB에는 sha256 해시만 있습니다.

## 배포

GitHub Pages: `main` 브랜치 /(root). 파일을 고친 뒤 `main`에 올리면 1분 안에 반영됩니다.
`app.js`를 바꾸면 `index.html`의 `app.js?v=` 숫자를 올려 브라우저 캐시를 피합니다.
