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
| 📊 채널 트래픽 | 유튜브 5채널(4채널+@눈깜빡) 조회·구독, 인포크·쿠팡·알리 제휴 실적 + **등록 상품 수**(제휴 3카드) + **SNS 활동**(인스타·스레드·유튜브 커뮤니티 누적 게시) (최신 스냅샷) + 상단 `📊 채널 운영 평가` 박스 |
| 🏠 IoT 현황 | 생활모드·재실·실내 온습도, **원격 제어**(생활모드 5버튼 · ⚡ 기기 순차 제어 6종 · 멀티탭 구별 ON/OFF · 빅스비 볼륨/정지), 멀티탭 6개×구별 상태, 수경재배·보안·기기 응답 |

## 🌙 다크 모드 (2026-12-14)

헤더 우측 `🌙 다크` / `☀️ 라이트` 버튼으로 3탭 전체(사무실 패널·메신저 말풍선·트래픽 카드·IoT 전광판/도트/버튼)를 한 번에 바꿉니다. 로그인 화면도 같은 테마를 따릅니다.

- **저장**: 선택은 `localStorage['ls-theme']`(`dark`/`light`)에 남고, 저장 전에는 `prefers-color-scheme`(시스템 설정)을 따릅니다. 첫 페인트 전에 `<head>` 인라인 스크립트가 테마를 정해 흰 화면이 번쩍이지 않습니다.
- **구현**: `:root`의 표면·경계 토큰(`--surface*`·`--tint*`·`--track`·`--field-line`·`--line-strong`·`--on/--lock/--dim`·`--age*` 등)만 `[data-theme="dark"]`에서 갈아 끼우고, 그라데이션·모드 타일처럼 토큰으로 안 되는 곳만 개별로 덮습니다. 새 컴포넌트도 하드코딩 대신 이 토큰을 쓰면 두 테마에 자동으로 맞습니다.
- **검증(2026-12-14 라이브)**: 3탭 × 1280px·390px에서 문서 `scrollWidth = clientWidth`(가로 넘침 0), 화면 밖으로 삐져나온 요소 0.

## 🛒 트래픽 탭의 제휴 상품 수 · SNS 활동 (2026-12-14)

트래픽 탭 stat 카드가 4장에서 5장이 됐고, 제휴 3카드에는 **등록 상품 수**가, 맨 끝에는 **SNS 활동** 카드가 붙었습니다.

| 카드 | 큰 숫자 | 보조 줄 | 하단 상품 수 |
|---|---|---|---|
| 인포크 | 방문 102회 | 클릭 0 | `상품 25개 (쿠팡 19 / 알리 6)` |
| 쿠팡 파트너스 | 수익 0원 | 클릭 6 | `등록 19개` |
| 알리 제휴 | 예상 $16.14 | 외부클릭 15 · note | `등록 6개` |
| SNS 활동 | 누적 15건 | `인스타 2 · 스레드 2 · 유튜브 커뮤니티 11` | — |

- **데이터 위치**: `public.channel_counts`(플랫폼 1행) — 30분 트래픽 스냅샷(`traffic_snapshots`)과 완전히 분리. 화면은 `get_channel_counts()` 한 번으로 읽는다.
- **인포크 상품 수** = 페이지의 고유 제휴 링크 수(쿠팡 + 알리). 인포크 자체 합계는 서버가 두 값을 더해 준다.
- **SNS 활동** = `@comma.seat` 인스타·스레드 게시물 + 5채널 유튜브 커뮤니티 게시물 누적. 플랫폼 로그인이 필요해 자동 수집하지 않고, 배치 인자나 아래 스크립트로 갱신한다(2026-12-14 기준 인스타 2 · 스레드 2 · 커뮤니티 11 = 15).
- **값이 없을 때**: 화면은 `COUNT_FALLBACK`(25/19/6 · 15/2/2/11)으로 채워 깨지지 않는다. `updated_at`은 카드 `title`에 `12/14 13:30 갱신`으로 보인다.

### 🔄 하루 1회 20:45 배치

```bash
python3 scripts/sync_partner_counts.py --dry-run     # 저장 없이 파싱 결과만
python3 scripts/sync_partner_counts.py               # 인포크 상품 수만 갱신(저장)
python3 scripts/sync_partner_counts.py --instagram 2 --threads 2 --youtube-community 11   # SNS까지 함께
```

- 인포크 페이지 HTML에서 `link.coupang.com/...` · `s.click.aliexpress.com/e/...` 고유 링크를 센다. 페이지 카드(앵커) 수·중복 수·바이트도 `detail`에 남겨 나중에 검산할 수 있다.
- 상품이 5개 미만으로 잡히면 **페이지 구조 변경으로 보고 저장하지 않고 종료 코드 1** — 기존 값을 0으로 덮지 않는다.
- 저장 경로: `SUPABASE_PAT`(Management API SQL) → 없으면 `LAB_MESSENGER_IOT_PUSH_TOKEN`(`push_channel_counts` RPC).
- 트래픽 보고서(20:55) 직전에 돌아 화면·보고서가 같은 숫자를 본다.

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
| `010_channel_counts.sql` | `channel_counts`(제휴 등록 상품 수·SNS 누적 게시 수 1행/플랫폼)·`push_channel_counts()`·`get_channel_counts()` |
| `scripts/sync_partner_counts.py` | 인포크 페이지 제휴 링크를 세어 상품 수를 올리고, `--instagram/--threads/--youtube-community` 로 SNS 게시 수도 같은 쓰기로 갱신 (하루 1회 20:45) |
| `008_traffic_cron_phases.sql` | 트래픽 자동 수집 3단계(pg_cron·pg_net) |
| `009_iot_commands.sql` | `iot_commands`(명령 큐)·`enqueue_iot_command()`·`claim_iot_commands()`·`complete_iot_command()`·`get_recent_iot_commands()` + 잠금 구멍 판정 + `device_seq`(기기 순차 제어) |
| `011_seasonal_switches.sql` | `iot_seasonal_switches`(계절 가전 자동화 스위치 4종)·`set_iot_seasonal_switch()`(대표 계정)·`get_iot_seasonal_switches()`(VM 토큰) |
| `013_iot_local_speaker.sql` | `iot_local_speaker`(구글 미니 로컬 상태 1행)·`push_local_speaker()`(토큰 RPC)·대표 읽기 RLS/Realtime |
| `014_iot_local_claim.sql` | `claim_local_iot_commands()`(미니PC 전용)·기존 `claim_iot_commands()`에서 `payload.local=true` 제외 |
| `iot-speaker-local*.js` | IoT 현황 구글 미니 스피커 로컬 볼륨 카드(상태·슬라이더·±10%·음소거·실패 사유) |
| `worker/home_cast_bridge.py` | `tools/home_cast` 공유 탐색 어댑터 + pychromecast 폴백 |
| `worker/local_speaker_agent.py` | 미니PC 로컬 에이전트(명령 claim → 볼륨 실행 → 상태/결과 push, 야간·상한 가드) |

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

## 🔊 구글 미니 스피커 로컬 볼륨 (2026-12-18 미니PC 이후)

구글 홈 API는 비공개 게이트라 클라우드 경로로 볼륨을 못 바꿉니다. 12/18 미니PC가 집 Wi-Fi에 들어오면 `pychromecast`로 mDNS `_googlecast._tcp`(UDP 5353) 탐색 → 로컬 8009 연결로 볼륨·음소거를 읽고 씁니다. 토리(GCP VM)는 집 LAN 밖이라 실행하지 않고, 관제실·Supabase가 명령 전달과 기록만 맡습니다.

- **명령 흐름**: `iot_commands`의 기존 `speaker_volume` 큐를 그대로 쓰고 payload에 `local:true`를 붙입니다. `014_iot_local_claim.sql`이 VM claim에서 이 명령을 빼고 미니PC `claim_local_iot_commands()`만 가져가게 합니다. 완료는 기존 `complete_iot_command()`를 재사용합니다.
- **상태 표시**: `iot_local_speaker` 1행을 카드가 실시간으로 읽어 볼륨(%)·음소거·온라인·실패 사유(오프라인·다른 방 기기·Wi-Fi 불일치·pychromecast 미설치)를 보여 줍니다.
- **안전장치**: `home_cast` 방송 허용시간과 같은 **07:00~22:30 KST**에는 볼륨 변경 가능, 야간에는 조정 잠금(음소거만 허용). 상한은 기본 **80%**(`HOME_CAST_MAX_VOLUME`로 조정). 화면과 에이전트 양쪽에서 막습니다.
- **미니PC 실행**:
  ```powershell
  pip install pychromecast
  # worker/.env 에 LAB_MESSENGER_IOT_PUSH_TOKEN 설정. 필요 시 HOME_CAST_DEVICE_NAME / HOME_CAST_MAX_VOLUME
  python worker\local_speaker_agent.py
  ```
  탐색·연결은 `HOME_CAST_SHARED_DIR`(또는 형제 `rider-manager/tools/home_cast`)의 공유 코드를 먼저 쓰고, 없을 때만 pychromecast로 폴백합니다. 방화벽에서 UDP 5353·TCP 8009 허용, 스피커는 구글 홈 앱 등록 상태여야 합니다.
- **확인**: `390`(모바일 프리뷰)·`1280` 폭과 다크모드에서 카드 줄바꿈·대비를 확인한 뒤 배포합니다.

## 🌡️ 계절 가전 자동화 스위치 (2026-12-14)

IoT 현황 탭의 **🌡️ 계절 가전 자동화** 카드에서 가전 4종의 자동 제어를 켜고 끕니다.

| 스위치 | 초기값 | 끄면 멈추는 것 |
|---|---|---|
| 가습기 (`5-3`) | **OFF** | 습도 45% 이하 ON / 55% 이상 OFF 자동 제어 |
| 에어컨(냉방) | **OFF** | 여름 4단계 에어컨 자동 ON/OFF (선풍기 단계는 그대로) |
| 온풍기 | **ON** | 시간대별 목표 온도 자동 켜기·끄기 |
| 전기장판 | **ON** | 자동 켜기 + 취침 감지 판정의 전기장판 신호(끄는 정리는 그대로) |

- **저장**: `public.iot_seasonal_switches` 1행/가전. 화면은 `set_iot_seasonal_switch(p_key, p_enabled)` RPC로만 바꾸고 표를 직접 UPDATE 하지 않는다.
- **VM 반영**: 집 VM의 `iot_seasonal_switches.py`가 `get_iot_seasonal_switches(토큰 sha256)`를 60초 캐시로 읽고, `iot_automation_daemon.py` 규칙 4종과 `iot_mcp_server._life_blanket`이 그 값을 따른다. 표를 못 읽으면 마지막 값 → 초기값 순서로 판단한다.
- **화면 표시**: 카드 아래 줄에 `VM 확인 시각`과 표·VM 값이 다를 때 `VM 반영 대기`를 보여 준다(상태 스냅샷 `payload.seasonal_switches`).

## 배포

GitHub Pages: `main` 브랜치 /(root). 파일을 고친 뒤 `main`에 올리면 1분 안에 반영됩니다.
`app.js`를 바꾸면 `index.html`의 `app.js?v=` 숫자를 올려 브라우저 캐시를 피합니다.
