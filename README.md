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
| 🏠 IoT 현황 | 생활모드·재실·실내 온습도, **원격 제어**(생활모드 5버튼 · ⚡ 기기 순차 제어 6종 · 멀티탭 구별 ON/OFF · 빅스비 볼륨/정지), 멀티탭 6개×구별 상태, 수경재배·보안·기기 응답 |

## 🌙 다크 모드 (2026-12-14)

헤더 우측 `🌙 다크` / `☀️ 라이트` 버튼으로 3탭 전체(사무실 패널·메신저 말풍선·트래픽 카드·IoT 전광판/도트/버튼)를 한 번에 바꿉니다. 로그인 화면도 같은 테마를 따릅니다.

- **저장**: 선택은 `localStorage['ls-theme']`(`dark`/`light`)에 남고, 저장 전에는 `prefers-color-scheme`(시스템 설정)을 따릅니다. 첫 페인트 전에 `<head>` 인라인 스크립트가 테마를 정해 흰 화면이 번쩍이지 않습니다.
- **구현**: `:root`의 표면·경계 토큰(`--surface*`·`--tint*`·`--track`·`--field-line`·`--line-strong`·`--on/--lock/--dim`·`--age*` 등)만 `[data-theme="dark"]`에서 갈아 끼우고, 그라데이션·모드 타일처럼 토큰으로 안 되는 곳만 개별로 덮습니다. 새 컴포넌트도 하드코딩 대신 이 토큰을 쓰면 두 테마에 자동으로 맞습니다.
- **검증(2026-12-14 라이브)**: 3탭 × 1280px·390px에서 문서 `scrollWidth = clientWidth`(가로 넘침 0), 화면 밖으로 삐져나온 요소 0.

## 내부 전용 도구 (탭 바에 없음)

- **🛒 제휴 카드 생성기** — 정책 안전 제휴 카드·캡션 생성기. 수동 입력 → 1080×1080 카드(변주 5×4×3) + 대가성 문구 첫 줄 고정 캡션. 100% 브라우저(Canvas+localStorage), 서버·크롤링·자동 게시 없음
- **들어가는 주소**: https://fishboy917.github.io/lab-studio-messenger/affiliate.html ← 관제실과 완전히 분리된 별도 화면(로그인 불필요). 관제실(`/`)은 어떤 해시로 들어와도 3탭만 보여 주고, 옛 `#affiliate` 링크는 사무실로 열린다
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
| `index.html`, `app.js` | 대표용 화면 (정적, 3탭). 사무실 탭은 900px 이상에서 좌 사무실(60%)·우 메신저(40%) 2단, 그 아래는 1열. 제휴 카드 생성기는 들어 있지 않다 |
| `affiliate.html`, `affiliate.js` | 제휴 카드 생성기 **독립 화면**(내부 전용, 관제실 로그인과 무관). `affiliate.js`는 Canvas 그리기·검증·localStorage 이력 |
| `preview-mobile.html` | PC에서 휴대폰 화면(390px)으로 보는 미리보기 |
| `preview-size.html` | `?w=1100&h=640&tab=office\|traffic\|iot` 로 원하는 크기·탭을 그대로 미리보기 |
| `001_schema.sql` | 1단계 스키마(tasks·messages·task_events·agents·deliveries, RLS·RPC·Realtime) |
| `002_iot_office.sql` | `iot_snapshots`(상태 1행)·`push_iot_snapshot()`·`get_office()` |
| `003_day_stats.sql` | `get_day_stats()` 오늘 전체/진행/종료 |
| `004_traffic.sql` | `traffic_snapshots`·`push_traffic_snapshot()` |
| `005_agent_status.sql` | `agents.status`·`status_note`·`status_at` + `get_office()` 확장 (직원 상태 점·말풍선, 'working'은 30분 뒤 자동 '대기') |
| `scripts/api.py` | 서버 측 에이전트 기록(메시지·상태·전달 로그) |
| `scripts/sql_exec.py` | Management API로 SQL 적용 (`SUPABASE_PAT`) |
| `scripts/set_iot_token.py` | 푸시 토큰의 sha256 해시만 DB에 등록 |
| `scripts/traffic_push.py` | 트래픽 스냅샷 JSON을 DB로 push |
| `006_traffic_read.sql` | `get_latest_traffic_payload()` — 자동 수집이 직전 추적 영상·제휴 수치를 이어받는 읽기 함수 |
| `008_traffic_cron_phases.sql` | 트래픽 자동 수집 3단계(pg_cron·pg_net) |
| `009_iot_commands.sql` | `iot_commands`(명령 큐)·`enqueue_iot_command()`·`claim_iot_commands()`·`complete_iot_command()`·`get_recent_iot_commands()` + 잠금 구멍 판정 + `device_seq`(기기 순차 제어) |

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

## IoT 원격 제어 (2026-12-14)

🏠 IoT 현황 탭에서 버튼을 누르면 집 GCP VM이 3초 안에 실행하고, 결과를 화면에 남깁니다.

```
브라우저(대표 로그인) ──enqueue_iot_command()──▶ iot_commands (pending)
                                                     │  집 VM: iot-command-worker.service (3초 폴링)
                                                     ▼
                                   claim_iot_commands() → running
                                   iot_mcp_server 함수 실행(Tuya·SmartThings)
                                   complete_iot_command() → done / failed
                                   iot_snapshot_push.py 1회 → iot_snapshots 갱신 → 화면 즉시 반영
```

- **생활모드**: 취침 · 굿모닝 · 휴식 · 휴식 끝 · 환기 20분 — **귀가·외출은 재실(Wi-Fi) 자동 전환이 맡으므로 수동 버튼에서 뺐습니다**(2026-12-14).
- **⚡ 기기 원클릭 순차 제어 6종**(2026-12-14): `device_seq` 명령 1건으로 워커가 `iot_mcp_server`의 순차 제어 함수를 그대로 부릅니다 — 보조 선풍기(`sub_fan`: 2-2 전원 → IR → 회전 4회 → 화장실 조명 Off) · 메인 선풍기(`main_fan`: 2-1 → IR → 회전) · 온풍기(`heater`: 플러그 → IR 모드·풍량) · 방 조명(`room_light`: 2-4, 끌 때 3-USB 리셋) · 화장실 선풍기(`bath_fan`: 헤이홈 IR) · 전기장판(`blanket`: SmartThings 플러그). 이미 그 상태면 기기를 다시 건드리지 않고 건너뜁니다.
- **멀티탭 1~6번 구별 ON/OFF**: 이미 켜짐/꺼짐은 건너뛰고, 전자레인지 20분·전기포트 10분 같은 기존 자동 OFF 규칙을 그대로 탑니다. 6번(수경재배)을 끌 때는 한 번 더 확인합니다.
- **잠근 구멍**: `1-2`(공유기)·`3-4`(로보락 충전)·`3-3`(접속불량)은 DB RPC·VM 워커·화면 세 곳에서 모두 막습니다.
- **빅스비 스피커**: 볼륨 18/45/65% 프리셋 + 슬라이더 + 재생 정지. 볼륨은 보낸 뒤 실제 값을 다시 읽어 `실제 %`로 보여 줍니다.
- VM 설치·확인: `projects/stackchan-iot-bridge/install_iot_command_worker.sh`, `journalctl -u iot-command-worker.service`

## 배포

GitHub Pages: `main` 브랜치 /(root). 파일을 고친 뒤 `main`에 올리면 1분 안에 반영됩니다.
`app.js`를 바꾸면 `index.html`의 `app.js?v=` 숫자를 올려 브라우저 캐시를 피합니다.
