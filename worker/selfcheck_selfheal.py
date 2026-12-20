#!/usr/bin/env python3
"""selfcheck_selfheal.py — mw_selfheal.py 모듈 검증 스크립트."""
try:
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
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
    """화이트리스트 정리 작업 검증 (실제 파일 건드리지 않음)"""
    import tempfile
    from unittest.mock import patch
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        
        # Monkey patch paths
        with patch.object(S, 'TEMP_DIR', tmp_path), \
             patch.object(S, 'WORKER_LOG_PATH', tmp_path / "worker.log"), \
             patch.object(S, 'LOGS_DIR', tmp_path / "logs"), \
             patch.object(S, 'PYCACHE_DIR', tmp_path / "pycache"):
            
            # Create test files
            new_file = tmp_path / "new_file.txt"
            old_file = tmp_path / "old_file.txt"
            new_file.write_text("new")
            old_file.write_text("old")
            
            # Make old file appear 8 days old
            old_mtime = time.time() - (S.WHITELIST_DELETE_DAYS + 1) * 86400
            os.utime(old_file, (old_mtime, old_mtime))
            
            # Create oversized log file
            log_path = S.WORKER_LOG_PATH
            log_path.write_bytes(b"x" * (S.WORKER_LOG_MAX + 1))
            
            # Run cleanup
            cleaned = S.cleanup({})
            
            # Verify
            assert any("TEMP 폴더" in item["message"] for item in cleaned)
            assert any("worker.log" in item["message"] for item in cleaned)
            assert not old_file.exists()  # Old file deleted
            assert new_file.exists()      # New file remains
            assert (tmp_path / "worker.log.1").exists()  # Log rotated
    
    print("✅ 화이트리스트 정리 검증 통과 (격리된 임시 폴더 사용)")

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
    # Check constants
    assert S.PURGE_ROW_LIMIT == 5000
    assert hasattr(S, 'PROTECTED_TABLES')
    assert len(S.PROTECTED_TABLES) == 5
    
    # Get purge SQL
    purge_func = inspect.getsource(S.purge_old_rows)
    assert "30 days" in purge_func
    
    # purge_old_rows 소스에는 f-string 원문 `LIMIT {PURGE_ROW_LIMIT}` 가 들어 있고, 상수 값은 5000 이다
    assert "LIMIT {PURGE_ROW_LIMIT}" in purge_func and S.PURGE_ROW_LIMIT == 5000
    
    # Check protected tables not in SQL
    for table in S.PROTECTED_TABLES:
        assert table not in purge_func
    
    # Check for proper DELETE syntax (no direct LIMIT on DELETE)
    assert "task_events" in purge_func and "unnest(ids)" in purge_func
    assert "ctid IN" in purge_func
    assert "= ANY(SELECT ids" not in purge_func
    
    print("✅ 30일 정리 SQL 안전성 검증 통과")

if __name__ == "__main__":
    tests = [
        ("알림 제한", test_alert_throttling),
        ("화이트리스트 정리", test_cleanup_whitelist),
        ("자원 점검", test_check_resources),
        ("taskkill 금지", test_no_taskkill),
        ("SQL 안전성", test_purge_sql_safety),
    ]
    
    failed = 0
    for name, test in tests:
        try:
            test()
            print(f"✅ {name} 통과")
        except AssertionError as e:
            print(f"❌ {name} 실패: {str(e)}")
            failed += 1
    
    if failed == 0:
        print("SELFCHECK OK 5/5")
        sys.exit(0)
    else:
        print(f"SELFCHECK FAIL {failed}/5")
        sys.exit(1)
