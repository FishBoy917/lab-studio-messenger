# P1 — 사내 메신저 상주 워커 (`messenger_worker.py`)

관제실 사내 메신저(`https://fishboy917.github.io/lab-studio-messenger/`)에서 대표님이 글을 남기면,
**담당 직원(모아·로기·그록·토리)이 프로그램으로 직접 답장**한다. 루다(피클)가 대신 답하지 않는다.

## 동작

| 항목 | 값 |
|---|---|
| 폴링 | 5초 (state.json 의 `cursor` 이후 `sender_type='representative'` 글) |
| 담당 결정 | 이름 언급(모아·로기·그록·토리·마크) → 유튜브 링크면 마크 → 주제 키워드 → 기본 모아 |
| 실시간 현황 | 답장 직전에 `public.tasks`(대기·진행 15건 + 최근 8건) · `public.channel_counts` · `agents` 상태 · 로컬 `dev-status.json`(대기 상위 10건)을 읽어 프롬프트에 넣는다 |
| 마크(영상) | 글에 `youtube.com`/`youtu.be` 링크가 있거나 '마크'를 부르면 Gemini에 영상을 직접 넘겨(`file_data.file_uri`) 요약 + 우리 채널 적용(0원/유료)을 답한다. 무료 한도(429)면 재시도 없이 사실대로 답하고 15분 쉰다 |
| 토리 대기 | Tuya 쿼터 소진 동안 일반 키워드 라우팅에서 빼고, '토리' 이름이나 IoT 단어만 있는 글일 때만 답한다 |
| 모델 | 모아·토리: Gemini `gemini-3.5-flash-lite` (실패 시 `gemini-flash-lite-latest` → Groq)<br>로기·그록: Groq `openai/gpt-oss-120b` (실패 시 Gemini) |
| 답장 | `public.messages` 에 `sender_type='agent'`, `sender_id=<직원>` INSERT + 답장 직후 `agents.status/status_note` 갱신 |
| 지시 등록 | 대표님 글이 실행·개발·제작·조사 **지시**로 판단되면 `public.tasks` 에 `pending` 1건(담당 직원) + `task_events('created')` 등록, 답장 끝에 `[지시 등록: #앞8자리]` 표기. 인사·단순 질문은 등록하지 않음 |
| 직원 공통 컨텍스트 | 미니PC 공유 폴더 경로를 모든 직원 프롬프트에 넣는다 — `D:\LabStudio\projects\lab-studio-messenger`(관제실·워커·`scripts\shorts_assembler.py`), `D:\LabStudio\projects\rider-manager`(Rider Log), `D:\LabStudio\audio\{beacon,blinking,comma,jikgu,sangchu,vector}`(6채널 BGM), `D:\LabStudio\workspace`(산출물) |
| 중복 방지 | ① 로컬 `state.json` 커서·처리 id ② DB `public.worker_claims` (message_id PK) — 여러 PC·크론이 동시에 돌아도 대표 글 1건에 답장 1건 |
| 로그 | `worker/worker.log` (2MB 넘으면 `worker.log.1` 로 회전) |
| 로기 자동개발 | `--no-rogi` 를 주지 않으면 같은 프로세스에서 `rogi_runner.start_loop()` 가 **30초마다** 로기 새 지시를 점검한다(아래 절) |

## 준비

`.env` (같은 폴더, 커밋 금지):

```
SUPABASE_PAT=<Supabase Management API 토큰 — scripts/api.py 와 같은 방식>
LAB_REF=odqxvjmllpmpbqgrdeyv
GEMINI_API_KEY=<Google AI Studio 키>
# P2 유튜브 실업로드(선택) — 기본 dry. live 는 worker/.env.example 의 LAB_UPLOAD_MODE·YOUTUBE_OAUTH_* 참고.
# 토큰 파일: D:\LabStudio\workspace\.secrets\youtube_oauth.json (scripts/youtube_oauth_setup.py 로 발급)
GROQ_API_KEY=<Groq 키 — 없으면 Gemini 만으로 동작>
GROQ_MODEL=openai/gpt-oss-120b
WORKER_INTERVAL=5
```

`.env.example` 을 복사해 값을 채운다. **키가 없으면 워커는 "SUPABASE_PAT 가 없습니다"로 즉시 종료**한다(조용히 도는 것 없음).
비밀값은 코드·로그·메신저 본문에 남기지 않는다.

## 실행

```powershell
python worker\messenger_worker.py --once --dry-run     # 답장 문구만 확인 (INSERT 없음)
python worker\messenger_worker.py --once               # 한 번만 실제 처리
python worker\messenger_worker.py                      # 상시 (5초 폴링, 콘솔 창 있음)
pythonw worker\messenger_worker.py                     # 상시, 창 없이
```

### Windows 작업 스케줄러 등록 (로그온 시 자동 시작)

```powershell
powershell -ExecutionPolicy Bypass -File worker\install_task.ps1
Get-ScheduledTask -TaskName LabStudio_P1_MessengerWorker | Select TaskName, State
```

해제: `Unregister-ScheduledTask -TaskName LabStudio_P1_MessengerWorker -Confirm:$false`

## 로기 0원 자동개발 실행기 (`rogi_runner.py`)

미니PC에는 Copilot CLI 가 없다. 그래서 **무료 API(Gemini / Groq) + git** 만으로 로기의 개발 지시를
실제 코드 수정 → 구문 검증 → 커밋·푸시까지 잇는 실행기다. 메신저 워커가 30초마다 이 실행기를 한 번씩 돌린다.

| 항목 | 값 |
|---|---|
| 대상 지시 | `public.tasks` 의 `assignee in ('로기','rogi')` + `status='pending'` + **활성 시각 이후 생성** |
| 활성 시각 | 처음 실행 때의 시각(`rogi_state.json` 의 `since`). 그 전에 쌓인 12/22 대기 지시는 자동 실행하지 않는다 |
| 제외 | `start_after` 가 미래인 지시(예: `2026-12-22 minipc`), 저장소에 미커밋 변경이 있을 때 |
| 모델 | Gemini `gemini-3.5-flash` → `gemini-3.5-flash-lite` → `gemini-flash-lite-latest` → Groq `openai/gpt-oss-120b`(축약 컨텍스트) |
| 저장소 | lab-studio-messenger(기본) · 지시에 라이더·장부·배달 단서가 있으면 rider-manager |
| 적용 | 찾을 원문 → 바꿀 원문(JSON). 찾을 원문은 그 파일 안에서 **정확히 1번** 나와야 한다 |
| 검증 | `.py` → `py_compile`, `.js` → `node --check`, `.json` → `json.loads`, `.html` → script 태그 짝 |
| 결과 | 통과 시 `git add` → `commit` → `push origin HEAD:main` → `completed` + 메신저에 커밋 해시 보고 |
| 실패 | 구문 검증 실패 → 파일 원복 후 `on_hold` · 푸시 실패 → `git reset --hard` 후 `on_hold` · 모델 503·429 → `pending` 으로 돌려 다음 점검에서 재시도(3회) |
| 한도 | 한 시간 자동 커밋 `ROGI_MAX_PER_HOUR`(기본 6)건, 한 번에 파일 4개·파일당 200KB |
| 금지 | `.env`·비밀값·state/log/lock·`node_modules`·`.git` 수정 금지, 파일 삭제 금지, 통째 덮어쓰기 금지 |
| 로그·상태 | `worker/rogi.log`(2MB 회전), `worker/rogi_state.json` |

```powershell
python worker\rogi_runner.py --once                  # 새 지시 1건 처리
python worker\rogi_runner.py --once --dry-run        # 모델·검증까지만, 적용·커밋·푸시·DB 변경 없음
python worker\rogi_runner.py --once --task 8f2a1c4e  # 특정 지시 하나만 (활성 시각 무시)
python worker\rogi_runner.py                         # 단독 상시 (30초)
```

`.env` 추가 항목: `ROGI_INTERVAL=30`, `ROGI_MAX_PER_HOUR=6`, `ROGI_REPO`, `ROGI_RIDER_REPO`, `ROGI_SINCE`(선택).

## 안전 규칙 (프롬프트에 강제)

- 확인된 사실 밖의 시스템 이름·절차·수치·마감시각을 만들어 쓰지 않는다.
- 하지 않은 일을 했다고 말하지 않는다. 진행 상황은 노션 상태창·tasks 기록 기준이며, 워커는 그 내용을 실시간 조회하지 않는다고 답한다.
- 비밀값(비밀번호·토큰·키)은 절대 쓰지 않는다.
- 답장은 존댓말 2~4문장, 첫 문장에서 질문에 바로 답한다.

## 지금 상태 (2026-12-18 새벽 — 최종 통합판)
- 직원 5명: **모아·로기·그록·마크**가 답장하고 **토리**는 Tuya 쿼터 회복 전까지 대기(`agents.status='offline'`).
- 답장 전 **실시간 현황**(tasks·channel_counts·agents·dev-status) 주입 — "확인 안 했다" 류 답이 없다.
- **마크**는 유튜브 링크를 Gemini 영상 입력으로 직접 보고 요약한다(무료 한도 429면 정직하게 답하고 15분 쉰다).
- 미니PC(`K-Auto-Office`) `D:\LabStudio\projects\lab-studio-messenger\worker\` 에서 **5초 상시 워커**가 돈다 (`LabStudio_P1_MessengerWorker`, 로그온 자동 시작).
- 같은 프로세스에서 **로기 자동개발 실행기**가 30초마다 `public.tasks` 의 로기 새 지시를 확인한다.
- 공유 폴더 경로가 모든 직원 프롬프트에 들어가고, 지시는 `public.tasks` 로 자동 등록된다(위 표).
- 관제실 5분 감시(`scheduled-actions/💬-사내-메신저-지시-수신-감시/`)는 안전망으로 같은 워커를 `--once` 로 돌린다 — 중복 답장은 `worker_claims`, 중복 지시 등록은 `worker_claims` 다음 단계에서 막힌다.
- 상태 파일 위치는 `WORKER_STATE_DIR`(기본: 이 폴더)로 바꿀 수 있다 — 읽기 전용 마운트에서 도는 크론용.


## 제작회의 게이트 (2026-12-19 · 대표님 지시 #56661)

소싱 → A1 영상제작 **직전**에 소재 1건을 `worker/mw_a1_meeting.py::run_production_meeting()` 로 점검한다.
`mw_a1_producer.produce_video()` 첫머리에서 호출하고, `run_production()` 은 차단 시 렌더링(대본·장면 이미지 소싱·TTS·FFmpeg·업로드·마크 검수) 없이
`{"status": "skipped", …}` 를 돌려준다. 러너가 `schedule_runs.status='skipped'` · `note='🚫 제작회의 차단 — …'` ·
`evidence.gate` 에 판정 전체를 남기고, 사내 메신저에 루다 명의 1줄 경고를 남긴다. 수정 재제작(revision)은 게이트를 생략한다.

| 점검 | 방식 | 기준 |
|---|---|---|
| ① 유효기간 | 하드 규칙 | `detail.valid_until`(또는 `expires_at`·`deadline`)이 오늘(KST)보다 이전이면 차단 |
| ② 시각 자료 | 하드 규칙 | **쉼표의자리·쉼표 직구템** = 실물 상품 사진(`product`) 1장 이상 필수 · **등대지기** = 정부·지자체 공식 포스터/공고문(`official`) 1장 이상 필수 · **벡터·오늘의 한 장·눈깜빡** = 확보 이미지 또는 `mw_a1_images.CHANNEL_QUERIES` 자동 실사 소싱 |
| ③ 시의성·적합성 | Gemini 무료 텍스트 판독 (전부 실패 시 보수적 차단) | 시기·유행·시의성(지금 올려도 되는지) + 채널 타겟·수익/조회 적합성. **벡터 = 뉴스 헤드라인 요약이면 fail, 배달 노동자 생계·현장 영향 다각도 검증이어야 pass** |

- 입력은 `schedule_plan.detail` 의 선택 필드 `images`(`["경로 또는 URL", …]` 또는 `[{"src","kind","note"}]`) · `image_kind`(`product`/`official`/`scene`) · `valid_until`(YYYY-MM-DD) · `image` · `poster_url` · `official_image_url`.
  필드가 없어도 `memo`·`link`·연결 task description 안의 `D:\…\*.jpg|png|webp` 경로, 이미지 URL, `*.go.kr`·`*.or.kr` 공식 URL 을 주워 온다.
- 로컬 경로는 **서버에 실제 파일이 있고**(4KB 이상 이미지) URL 은 이미지 URL(공식 요건은 `official` 이면 공식 URL 허용)이어야 인정한다.
- **마크 1차 시청각 검수**(`AUDIT_PROMPT`)에 ⑨ 사물·실사 이미지 항목이 추가됐다 — 배경 그라데이션·자막만 있고 주제에 맞는 사물/실사 이미지가 보이지 않으면 무조건 fail.
  `meta.images` 유효 이미지가 **0장이면 렌더 직후(업로드·검수 전) 사전 차단**(`reason='no_images'`, verdict `overall=fail`, fatal_defects `no_images`) · `audit_video()` 도 Gemini 를 부르지 않고 사전 불합격을 돌려준다.
- 소싱 규칙은 `mw_config.SOURCING_RULES`(→ `SYSTEM_RULES`)로 전 직원 프롬프트에 고정 — 쇼핑 2채널 실물 이미지/샘플 필수 · 등대지기 공식 포스터/공고문 필수 · 벡터 생계·현장 영향 다각도 검증.

### 추가 — 쇼핑 상세페이지 풀 정보 (#56724) · 역할 분리 (#56741)

- **역할 분리**: 모아(소싱 담당)는 `SOURCING_RULES` 를 **필수 입력 조건**으로 받는다 — 쇼핑 2채널 = 실물 이미지 + 상세페이지 풀 정보 4종 · 등대지기 = 정부·지자체 공식 포스터/공고문 · 벡터 = 배달 노동자 관점 이슈(생계·현장 영향 다각도). **제작회의 게이트**는 모아가 가져온 소싱 결과가 이 규칙을 충족하는지 + 현재 시의성·유행에 맞는지 사전 체크·반려하는 역할이다(게이트는 소재를 만들지 않는다).
- **쇼핑 2채널 상세페이지 풀 정보 체크리스트** (`detail.product_info` dict 또는 `memo`·`description` 텍스트):
  1) 고화질 실물·디테일 이미지 여러 컷 — 유효 실물 이미지 **2컷 이상**(대표 컷 + 사용/크기/구성품 컷)
  2) 상세 스펙(사이즈·무게·재질·색상/옵션·구성품)
  3) 핵심 소구점 3가지 + 실사용 단점/주의사항
  4) 원가·배송비·배송 소요일 (+ 인증/원산지 여부 — 가능 범위)
  → 빠진 항목이 있으면 게이트가 차단하고 `evidence.gate.checks.sourcing.missing` 에 빠진 항목을 남긴다.
  예: `{"product_info": {"images": ["D:\\…\\main.jpg", "D:\\…\\size.jpg"], "specs": "22×15cm·180g·ABS", "selling_points": ["…","…","…"], "cautions": "…", "cost": "도매 3,800원", "shipping_fee": "무료", "delivery_days": "3~5일", "certification": "KC", "origin": "중국"}}`
