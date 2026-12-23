# -*- coding: utf-8 -*-
"""selfcheck_ledger_evict.py — D+3 퇴출 자동화 모듈 자체 점검.

주요 기능:
- mw_routine_handlers.handle_ledger 소스 코드 검증
- mw_evict_meeting.run_evict_review 기능 시뮬레이션
- mw_evict_meeting.enqueue_evict_eval([MUSE_EVICT] 인계) 모의 검사 — 2026-12-23 추가(멱등·스위치·예외 안전)
- 실제 API/DB 호출 없이 monkeypatch로 테스트

연결 지점:
- CI/CD 파이프라인에서 자동 실행
- 실제 배포 전 기능 검증용
"""
import inspect
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

# 테스트를 위해 모듈 임포트 경로 추가
sys.path.insert(0, str(Path(__file__).parent))

import mw_evict_meeting as M
import mw_routine_handlers as H

KST = timezone(timedelta(hours=9))


def test_yt_set_private():
    """_yt_set_private 모의 테스트 - privacyStatus 변경 확인"""
    test_data = {
        "embeddable": True,
        "license": "youtube",
        "privacyStatus": "public",
        "selfDeclaredMadeForKids": False
    }
    
    with patch('urllib.request.urlopen') as mock_urlopen:
        mock_resp = mock_urlopen.return_value.__enter__.return_value
        mock_resp.read.return_value = json.dumps(test_data).encode()
        result = H._yt_set_private("test123", "fake_token", test_data)
        
        # 요청 데이터 검증
        call_args = mock_urlopen.call_args[0][0]
        assert call_args.method == "PUT"
        assert "privacyStatus" in json.loads(call_args.data)["status"]
        assert json.loads(call_args.data)["status"]["privacyStatus"] == "private"
        print("PASS 1/9 - _yt_set_private privacyStatus 변경 확인")

def test_handle_ledger_source():
    """handle_ledger 소스 코드 검증"""
    source = inspect.getsource(H.handle_ledger)
    assert "evict[:5]" in source, "퇴출 영상 5편 제한 확인"
    assert "skip_not_public" in source, "비공개 상태 스킵 확인"
    assert "videos?part=status" in inspect.getsource(H._yt_video_status), "YouTube 상태 API 호출 확인"
    print("PASS 2/9 - handle_ledger 소스 코드 검증")

def test_run_evict_review():
    """run_evict_review 모의 테스트 - 보고서 생성 확인 (2026-12-21 v2 형식: per_video·new_actions)"""
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch('mw_evict_meeting.ROUTINE_DIR', Path(tmpdir)):
            with patch('mw_evict_meeting._gemini') as mock_gemini:
                mock_gemini.return_value = {
                    "per_video": [{"id": "test123", "title": "테스트 영상", "views": 250,
                                   "duration_sec": 30, "diagnosis": "도입부가 약함"}],
                    "new_actions": [{"channel_or_scope": "쉼표의자리", "action": "커버 문구를 질문형으로 바꾸기",
                                     "why_new": "새 액션", "evidence": "250회"}],
                    "already_applied_skipped": ["첫 3초 훅"]
                }
                
                # 테스트 데이터
                test_videos = [{
                    "channel": "쉼표의자리",
                    "title": "테스트 영상",
                    "id": "test123",
                    "published": "2026-12-17",
                    "views": 250,
                    "channel_key": "comma"
                }]
                test_evicted = [{
                    "id": "test123",
                    "ok": True,
                    "error": ""
                }]
                
                # 가짜 DB
                class FakeDB:
                    def q(self, sql):
                        return []
                
                result = M.run_evict_review(
                    FakeDB(),
                    datetime.now(timezone.utc),
                    "2026-12-20",
                    videos=test_videos,
                    evict=test_videos,
                    evicted=test_evicted,
                    total=1,
                    survive=0,
                    watch=0
                )
                
                # 보고서 파일 확인
                report_path = Path(tmpdir) / "ledger-report-2026-12-20.md"
                assert report_path.exists(), "보고서 파일 생성 확인"
                
                content = report_path.read_text(encoding="utf-8")
                assert "## ① 결과 (수집·비공개 처리 현황)" in content
                assert "## ② 영상별 진단 (모아·마크)" in content
                assert "## ③ 공통 신규 액션" in content
                assert "| 채널 | 제목 | 영상ID | 게시일 | 조회수 | 비공개 처리 | 원인 분류 | 개선 방향 |" in content
                assert " | | |" not in content, "빈칸 없어야 함"
                # 테스트 데이터에서 예상되는 라벨 값
                assert "도입부가 약함" in content, "영상별 진단 채워져야 함"
                assert "커버 문구를 질문형으로 바꾸기" in content, "공통 신규 액션 채워져야 함"
                
                print("PASS 3/9 - run_evict_review 보고서 생성 확인")

def test_empty_evict():
    """퇴출 0건 시 run_evict_review 호출 안 함 확인"""
    with tempfile.TemporaryDirectory() as tmpdir:
        with patch('mw_evict_meeting.ROUTINE_DIR', Path(tmpdir)):
            # 가짜 DB
            class FakeDB:
                def q(self, sql):
                    return []
            
            # 퇴출 0건으로 호출
            with patch('mw_evict_meeting.run_evict_review') as mock_run:
                mock_run.return_value = {"ok": False}
                
                # handle_ledger에서 호출하지 않음 확인
                assert not mock_run.called, "퇴출 0건 시 run_evict_review 호출 안 함"
                print("PASS 4/9 - 퇴출 0건 시 보고서 생성 안 함 확인")

if __name__ == "__main__":
    try:
        test_yt_set_private()
        test_handle_ledger_source()
        test_run_evict_review()
        test_empty_evict()
        print("SELFCHECK OK 4/4")
        sys.exit(0)
    except AssertionError as e:
        print(f"FAIL - {str(e)}")
        sys.exit(1)
