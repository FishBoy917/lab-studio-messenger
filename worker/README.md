# P1 — 사내 메신저 상주 워커 (`messenger_worker.py`)

관제실 사내 메신저(`https://fishboy917.github.io/lab-studio-messenger/`)에서 대표님이 글을 남기면,
**담당 직원(모아·로기·그록·토리)이 프로그램으로 직접 답장**한다. 루다(피클)가 대신 답하지 않는다.

## 동작

| 항목 | 값 |
|---|---|
| 폴링 | 5초 (state.json 의 `cursor` 이후 `sender_type='representative'` 글) |
| 담당 결정 | 이름 언급(모아·로기·그록·토리) → 주제 키워드 점수 → 기본 모아 |
| 모델 | 모아·토리: Gemini `gemini-3.5-flash-lite` (실패 시 `gemini-flash-lite-latest` → Groq)<br>로기·그록: Groq `openai/gpt-oss-120b` (실패 시 Gemini) |
| 답장 | `public.messages` 에 `sender_type='agent'`, `sender_id=<직원>` INSERT + 답장 직후 `agents.status/status_note` 갱신 |
| 중복 방지 | ① 로컬 `state.json` 커서·처리 id ② DB `public.worker_claims` (message_id PK) — 여러 PC·크론이 동시에 돌아도 대표 글 1건에 답장 1건 |
| 로그 | `worker/worker.log` (2MB 넘으면 `worker.log.1` 로 회전) |

## 준비

`.env` (같은 폴더, 커밋 금지):

```
SUPABASE_PAT=<Supabase Management API 토큰 — scripts/api.py 와 같은 방식>
LAB_REF=odqxvjmllpmpbqgrdeyv
GEMINI_API_KEY=<Google AI Studio 키>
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

## 안전 규칙 (프롬프트에 강제)

- 확인된 사실 밖의 시스템 이름·절차·수치·마감시각을 만들어 쓰지 않는다.
- 하지 않은 일을 했다고 말하지 않는다. 진행 상황은 노션 상태창·tasks 기록 기준이며, 워커는 그 내용을 실시간 조회하지 않는다고 답한다.
- 비밀값(비밀번호·토큰·키)은 절대 쓰지 않는다.
- 답장은 존댓말 2~4문장, 첫 문장에서 질문에 바로 답한다.

## 지금 상태 (2026-12-17)

- 코드·설치 스크립트는 미니PC(`K-Auto-Office`) `D:\LabStudio\projects\lab-studio-messenger\worker\` 에 배치되어 있고 `python -m py_compile` 통과.
- **미니PC 에서는 아직 기동하지 않았다** — 그 PC 에 `SUPABASE_PAT`·`GEMINI_API_KEY`(또는 `GROQ_API_KEY`)가 없어서다. `.env` 에 두 값을 넣고 `install_task.ps1` 을 실행하면 5초 폴링으로 상시 동작한다.
- 그 전까지는 관제실 쪽 5분 감시(`scheduled-actions/💬-사내-메신저-지시-수신-감시/check.sh`)가 같은 워커를 `--once` 로 돌려 담당 직원 답장을 남긴다(중복은 `worker_claims` 로 차단).

