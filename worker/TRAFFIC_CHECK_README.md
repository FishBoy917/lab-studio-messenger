# 트래픽·클릭 집계 연동 점검 가이드

## 개요
미니PC(K-Auto-Office) 도입 이후 쿠팡·알리·인포크·SNS 클릭/트래픽 집계 상태 점검용 모듈.

**작성일**: 2026-12-18  
**대상**: 로기(전산팀)  
**목적**: 12/13 이후 인포크 링크 클릭 카운터 초기화 원인 조사 및 전체 트래픽 파이프라인 점검

---

## 확인된 문제

### ① 인포크(life.market) 링크 클릭 카운터
- **증상**: 12/13부터 모든 링크 클릭 수가 0으로 초기화/미집계
- **방문자 수**: 정상 증가 중 (12/12: 96 → 12/13: 102 → 12/14: 111)
- **원인 후보**:
  1. API 엔드포인트 변경
  2. 인증 토큰 만료
  3. 응답 형식 변경 (clicks → click_count 등)
  4. 수집 크론/스케줄러 중단

### ② 쿠팡·알리·SNS 트래픽 수집
- **확인 필요**: 미니PC 로컬 환경에서 API/저빈도 브라우저 수집 파이프라인 동작 여부

---

## 점검 모듈 사용법

### 1. 전체 점검
```cmd
python worker\traffic_diagnostics.py
```
또는
```cmd
python worker\messenger_worker.py --traffic-check
```

### 2. 개별 항목 점검
```cmd
python worker\traffic_diagnostics.py --infocreate     # 인포크만
python worker\traffic_diagnostics.py --channels       # channel_counts만
python worker\traffic_diagnostics.py --coupang-ali    # 쿠팡·알리만
python worker\traffic_diagnostics.py --sns            # SNS 트래픽만
```

### 3. 결과 확인
- **보고서 저장 위치**: `worker/traffic_diagnostics.json`
- **콘솔 출력**: 점검 결과 요약 + 확인 필요 사항 목록

---

## 로기 확인 사항

### 인포크(life.market)
1. **환경변수 확인**
   - `.env` 파일에 `INFOCREATE_TOKEN` 존재 여부
   - `.env` 파일에 `INFOCREATE_API_URL` 존재 여부

2. **API 엔드포인트 확인**
   - 기존 엔드포인트가 여전히 유효한지
   - 새 API 버전으로 변경되었는지
   - 응답 형식 변경 여부 (JSON 구조, 필드명)

3. **수집 스크립트 확인**
   - `scripts/collect_traffic.py` 또는 유사 스크립트 존재 여부
   - 크론/작업 스케줄러 등록 상태
   - 마지막 실행 시각 및 로그

4. **실제 API 호출 테스트**
   ```python
   import urllib.request
   import json
   
   token = "YOUR_TOKEN"
   api_url = "YOUR_API_URL"
   
   req = urllib.request.Request(api_url)
   req.add_header("Authorization", f"Bearer {token}")
   with urllib.request.urlopen(req, timeout=30) as resp:
       data = json.loads(resp.read().decode("utf-8"))
   
   print(json.dumps(data, ensure_ascii=False, indent=2))
   ```

### 쿠팡·알리
1. **환경변수 확인**
   - `COUPANG_API_KEY`
   - `ALIEXPRESS_API_KEY`

2. **수집 방식 확인**
   - API 직접 호출 vs 스크래핑
   - 저빈도 브라우저(Selenium/Playwright) 사용 여부
   - 수집 주기 및 마지막 성공 시각

3. **public.channel_counts 테이블 확인**
   ```sql
   select platform, count, updated_at
   from public.channel_counts
   where platform in ('coupang', 'aliexpress')
   order by updated_at desc;
   ```

### SNS (유튜브·인스타·스레드)
1. **YouTube Data API**
   - `YOUTUBE_API_KEY` 환경변수
   - 일일 쿼터 상태 (10,000 units/day)
   - 마지막 성공 호출 시각

2. **Instagram/Threads**
   - 저빈도 브라우저 스크래핑 스크립트
   - 로그인 세션 유지 여부
   - 수집 실패 로그

3. **public.channel_counts 테이블 확인**
   ```sql
   select platform, count, updated_at
   from public.channel_counts
   where platform in ('instagram', 'threads', 'youtube_community')
   order by updated_at desc;
   ```

---

## 다음 단계

### 즉시 확인
1. `traffic_diagnostics.py` 실행 → 보고서 확인
2. `.env` 파일에서 API 키/토큰 존재 여부 확인
3. `public.channel_counts` 테이블 최신 갱신 시각 확인

### 심화 조사 (필요 시)
1. 인포크 API 실제 호출 테스트 (응답 형식 확인)
2. 수집 스크립트 로그 확인 (크론/스케줄러 실행 기록)
3. 미니PC 네트워크 환경 확인 (방화벽, VPN 등)

### 해결 후
1. 수집 파이프라인 정상화 확인
2. `public.channel_counts` 갱신 주기 모니터링
3. 관제실 화면에서 트래픽 수치 표시 확인

---

## 파일 구조

```
worker/
├── traffic_diagnostics.py       # 점검 모듈 (이 파일)
├── TRAFFIC_CHECK_README.md      # 이 가이드
├── traffic_diagnostics.json     # 점검 결과 보고서 (자동 생성)
├── messenger_worker.py          # 메인 워커 (--traffic-check 옵션 추가됨)
└── rogi_runner.py               # 로기 자동개발 실행기
```

---

## 연락처
- **작성자**: 프리랜서 개발자 (임시 유료 OpenRouter)
- **유지보수**: 로기(전산팀)
- **문의**: 대표님 → 로기 메신저
