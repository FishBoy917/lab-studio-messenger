#!/usr/bin/env python3
"""selfcheck_selfheal.py — mw_selfheal.py 모듈 검증 스크립트."""
import inspect
import sys
from pathlib import Path
from unittest.mock import patch

# 저장소 루트에서 모듈 임포트
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import worker.mw_selfheal as S

def test_alert_throttling():
    """알림 6시간 1회 제한 검증"""
    state = {}
    call_count = 0
    
    def mock_insert(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return True
    
    with patch('worker.mw_selfheal.insert_reply', mock_insert):
        # 첫 호출은 통과
        assert S._alert(None, "test", "Test 1", state)
        assert call_count == 1
        
        # 바로 다시 호출하면 차단
        assert not S._alert(None, "test", "Test 2", state)
        assert call_count == 1
    
    print("✅ 알림 6시간 1회 검증 통과")

import os
import time

def test_cleanup_whitelist():
    """화이트리스트 정리 작업 검증"""
    import tempfile
    from unittest.mock import MagicMock
    
    # 임시 파일 생성
    with tempfile.NamedTemporaryFile(dir=S.TEMP_DIR) as new_file, \
         tempfile.NamedTemporaryFile(dir=S.TEMP_DIR) as old_file:
        # 오래된 파일로 조작
        old_file_mtime = time.time() - (S.WHITELIST_DELETE_DAYS + 1) * 86400
        os.utime(old_file.name, (old_file_mtime, old_file_mtime))
        
        # worker.log 모의
        log_path = Path(S.__file__).parent / "worker.log"
        log_path.touch()
        log_path.write_bytes(b"x" * (S.WORKER_LOG_MAX + 1))
        
        # 정리 실행
        cleaned = S.cleanup({})
        
        # 검증
        assert any("TEMP 폴더" in item["message"] for item in cleaned)
        assert any("worker.log" in item["message"] for item in cleaned)
        assert Path(old_file.name).exists() is False  # 오래된 파일 삭제
        assert Path(new_file.name).exists() is True   # 새 파일 유지
    
    print("✅ 화이트리스트 정리 검증 통과")

def test_check_resources():
    """자원 점검 타입 검증"""
    issues = S.check_resources()
    assert isinstance(issues, list)
    for issue in issues:
        assert isinstance(issue, dict)
        assert "kind" in issue
        assert "key" in issue
        assert "message" in issue
    
    print("✅ 자원 점검 타입 검증 통과")

def test_no_taskkill():
    """taskkill 금지어 검증"""
    source = inspect.getsource(S)
    assert "taskkill" not in source.lower()
    
    print("✅ taskkill 금지어 검증 통과")

def test_purge_sql_safety():
    """30일 정리 SQL 안전성 검증"""
    source = inspect.getsource(S)
    assert "30 days" in source
    assert "limit 5000" in source
    
    # 화이트리스트 테이블 검증
    for table in ["mp4_reviews", "video_ledger", "commerce_products", 
                  "schedule_plan", "agents"]:
        assert table not in source
    
    print("✅ 30일 정리 SQL 안전성 검증 통과")

if __name__ == "__main__":
    try:
        test_alert_throttling()
        test_cleanup_whitelist()
        test_check_resources()
        test_no_taskkill()
        test_purge_sql_safety()
        print("SELFCHECK OK 5/5")
        sys.exit(0)
    except AssertionError as e:
        print(f"FAIL: {str(e)}")
        sys.exit(1)
