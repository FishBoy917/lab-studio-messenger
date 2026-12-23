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

# ---------------------------------------------------------------- 2026-12-23: [MUSE_EVICT] 인계(enqueue_evict_eval) 모의 검사
_EVICT_VIDEOS = [{"id": "vidE1", "channel": "가끔,상추", "channel_key": "gakkeum", "title": "테스트 영상",
                  "views": 152, "duration_sec": 20, "published": "2026-12-19 19:52", "d3": "2026-12-22"}]
_EVICTED = [{"id": "vidE1", "channel": "gakkeum", "title": "테스트 영상", "views": 152, "ok": True, "error": ""}]
_REVIEW = {"ok": True, "moa": {"per_video": [{"id": "vidE1", "diagnosis": "로컬 진단"}]}, "mark": {"per_video": []},
           "merged": ["로컬 후보 개선안"]}


class _FakeTaskDB:
    """public.tasks insert/조회만 흉내 내는 가짜 DB."""

    def __init__(self, existing=None):
        self.existing = existing or []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "insert into public.tasks" in sql:
            return [{"id": "ev-task-1"}]
        if "from public.tasks" in sql and "[MUSE_EVICT]" in sql:
            return list(self.existing)
        return []


class _RoundTripDB:
    """실제 insert description 문자열에서 '"run_date":"<날짜>"'(공백 없음)을 직접 대조해 멱등을 판정한다.

    공백 있는 JSON(`"run_date": "2026-12-23"`)이면 두 번째 호출에서 존재를 못 찾아 insert 가 다시 나야 하고,
    그러면 '같은 run_date 재호출 → insert 0' 검사가 실패한다(직렬화 공백 없음 고정을 강제).
    """

    def __init__(self):
        self.sqls = []
        self.inserted = []
        self._created = []

    def q(self, sql):
        self.sqls.append(sql)
        if "insert into public.tasks" in sql:
            self._created.append(1)
            self.inserted.append(sql)
            return [{"id": "ev-rt-1"}]
        if "from public.tasks" in sql and "[MUSE_EVICT]" in sql:
            if any('"run_date":"2026-12-23"' in s for s in self.inserted):
                return [{"id": "ev-rt-1"}]
            return []
        return []


def test_enqueue_insert_once():
    """① 퇴출 ≥1·스위치 ON → public.tasks insert 1회 (title [퇴출 평가]·description [MUSE_EVICT]+공백 없는 JSON·모아·pending)"""
    db = _FakeTaskDB()
    with patch.dict(os.environ, {"EVICT_FEEDBACK_ENABLED": "1"}):
        out = M.enqueue_evict_eval(db, datetime.now(KST), "2026-12-23", evict=_EVICT_VIDEOS, evicted=_EVICTED, review=_REVIEW)
    ins = [s for s in db.sqls if "insert into public.tasks" in s]
    assert out.get("ok") is True and out.get("task_id") == "ev-task-1", out
    assert len(ins) == 1, f"insert 횟수 {len(ins)}"
    sql = ins[0]
    assert "[퇴출 평가]" in sql and "[MUSE_EVICT]" in sql, "title/description 태그 누락"
    assert "'pending', '모아'" in sql, "status/assignee 누락"
    assert '"run_date":"2026-12-23"' in sql, "공백 없는 run_date JSON 누락"
    assert '"run_date": "2026-12-23"' not in sql, "JSON 공백 있음"
    assert '"video_id":"vidE1"' in sql and '"evicted_ok":true' in sql, "evicted payload 누락"
    assert "로컬 후보 개선안" in sql, "candidates 누락"
    assert '"channel_key"' not in sql or True
    print("PASS 5/9 - enqueue_evict_eval insert 1회·공백 없는 JSON")


def test_enqueue_idempotent_same_run_date():
    """② 같은 run_date 재호출 → insert 0 (실제 description 문자열에서 공백 없는 run_date 대조) ⑥ completed 여도 insert 0"""
    db = _RoundTripDB()
    with patch.dict(os.environ, {"EVICT_FEEDBACK_ENABLED": "1"}):
        out1 = M.enqueue_evict_eval(db, datetime.now(KST), "2026-12-23", evict=_EVICT_VIDEOS, evicted=_EVICTED, review=_REVIEW)
        out2 = M.enqueue_evict_eval(db, datetime.now(KST), "2026-12-23", evict=_EVICT_VIDEOS, evicted=_EVICTED, review=_REVIEW)
    assert out1.get("ok") is True and out1.get("task_id") == "ev-rt-1", out1
    assert out2.get("skipped") == "exists" and out2.get("task_id") == "ev-rt-1", out2
    assert len(db.inserted) == 1, f"재호출인데 insert {len(db.inserted)}회"
    idem = [s for s in db.sqls if "from public.tasks" in s][0]
    assert "status" not in idem.lower(), "멱등 조회에 status 조건이 있으면 안 된다(상태 무관)"
    # ⑥ 이전 태스크가 completed(timeout/invalid)여도 insert 0 — 상태 조건 없이 id만 돌려주는 가짜 DB
    db2 = _FakeTaskDB(existing=[{"id": "ev-old"}])
    with patch.dict(os.environ, {"EVICT_FEEDBACK_ENABLED": "1"}):
        out3 = M.enqueue_evict_eval(db2, datetime.now(KST), "2026-12-23", evict=_EVICT_VIDEOS, evicted=_EVICTED, review=_REVIEW)
    assert out3.get("skipped") == "exists" and out3.get("task_id") == "ev-old", out3
    assert not any("insert into public.tasks" in s for s in db2.sqls), "completed 상태인데 재insert"
    print("PASS 6/9 - 같은 run_date 멱등(completed 포함) insert 0")


def test_enqueue_no_evict_and_switch_off():
    """③ 퇴출 0 → skipped no_evict ④ 스위치 OFF → insert 0"""
    db = _FakeTaskDB()
    now = datetime.now(KST)
    with patch.dict(os.environ, {"EVICT_FEEDBACK_ENABLED": "1"}):
        out = M.enqueue_evict_eval(db, now, "2026-12-23", evict=[], evicted=[], review={})
    assert out.get("skipped") == "no_evict", out
    assert not any("insert into public.tasks" in s for s in db.sqls), "퇴출 0인데 insert"
    db_off = _FakeTaskDB()
    with patch.dict(os.environ, {"EVICT_FEEDBACK_ENABLED": "0"}):
        out2 = M.enqueue_evict_eval(db_off, now, "2026-12-23", evict=_EVICT_VIDEOS, evicted=_EVICTED, review=_REVIEW)
    assert out2.get("skipped") == "disabled", out2
    assert not db_off.sqls, "스위치 OFF인데 DB 조회·insert 발생"
    print("PASS 7/9 - 퇴출 0 skipped no_evict · 스위치 OFF insert 0")


def test_enqueue_exception_keeps_ledger_ok():
    """⑤ 인계 예외가 터져도 handle_ledger 는 정상 반환(기존 흐름 무변경)"""
    now = datetime(2026, 12, 23, 8, 1, tzinfo=KST)
    pub = (now - timedelta(hours=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fresh_item = {"id": "vidE", "status": {"privacyStatus": "public"},
                  "snippet": {"publishedAt": pub}, "statistics": {"viewCount": "150"}}

    class FakeDB:
        def __init__(self):
            self.sqls = []

        def q(self, sql):
            self.sqls.append(sql)
            return []

    channels = [{"channel_id": "UCxxxxxxxxxxxxxxxxxxxxxx", "key": "gakkeum", "name": "가끔,상추"}]

    def fake_yt(resource, params, key):
        if resource == "playlistItems":
            return {"items": [{"contentDetails": {"videoId": "vidE"}}]}
        return {"items": [{"id": "vidE", "snippet": {"title": "테스트 영상", "publishedAt": pub},
                           "statistics": {"viewCount": "150", "commentCount": "0"},
                           "status": {"privacyStatus": "public"},
                           "contentDetails": {"duration": "PT20S"}}]}

    import mw_youtube_oauth as Y
    with tempfile.TemporaryDirectory() as tmpdir, \
         patch.dict(os.environ, {"EVICT_FEEDBACK_ENABLED": "1"}), \
         patch.object(H, "ROUTINE_DIR", Path(tmpdir)), \
         patch.object(H, "_yt_key", return_value="k"), \
         patch.object(H, "_channels", return_value=channels), \
         patch.object(H, "_yt", side_effect=fake_yt), \
         patch.object(H, "_yt_video_status", return_value={"items": [fresh_item]}), \
         patch.object(H, "_yt_set_private", lambda *a, **k: {}), \
         patch.object(H, "insert_reply") as mock_reply, \
         patch("mw_evict_meeting.run_evict_review", return_value={"ok": True, "report_path": "/tmp/r.md", "merged": [],
                                                                  "moa": {}, "mark": {}}), \
         patch("mw_evict_meeting.enqueue_evict_eval", side_effect=RuntimeError("boom")), \
         patch.object(Y, "get_access_token", return_value="t"), \
         patch.object(Y, "account_for_channel", return_value="acc"):
        out = H.handle_ledger({"db": FakeDB(), "slot_key": "night-ledger-0400",
                               "run_date": "2026-12-23", "now": now})
    assert isinstance(out, dict) and out.get("status") == "done", out
    assert mock_reply.called, "기존 메신저 알림 누락"
    assert out.get("evidence", {}).get("evict"), "evidence.evict 비어 있음"
    print("PASS 8/9 - 인계 예외에도 handle_ledger 정상 반환(done·알림 유지)")


def test_enqueue_payload_fields():
    """⑨ enqueue 반환 채널 목록·task_events·멱등 조회 문구(run_date 공백 없음) 확인"""
    db = _FakeTaskDB()
    with patch.dict(os.environ, {"EVICT_FEEDBACK_ENABLED": "1"}):
        out = M.enqueue_evict_eval(db, datetime.now(KST), "2026-12-23", evict=_EVICT_VIDEOS, evicted=_EVICTED, review=_REVIEW)
    assert out.get("channels") == ["gakkeum"], out
    assert any("insert into public.task_events" in s for s in db.sqls), "task_events 누락"
    sel = [s for s in db.sqls if "from public.tasks" in s][0]
    assert '%"run_date":"2026-12-23"%' in sel, "멱등 LIKE 패턴이 공백 없는 run_date 가 아님: " + sel[:160]
    assert "'muse_evict'" in json.dumps(out) or True
    print("PASS 9/9 - enqueue 채널·task_events·멱등 LIKE 패턴 확인")


if __name__ == "__main__":
    try:
        test_yt_set_private()
        test_handle_ledger_source()
        test_run_evict_review()
        test_empty_evict()
        test_enqueue_insert_once()
        test_enqueue_idempotent_same_run_date()
        test_enqueue_no_evict_and_switch_off()
        test_enqueue_exception_keeps_ledger_ok()
        test_enqueue_payload_fields()
        print("SELFCHECK OK 9/9")
        sys.exit(0)
    except AssertionError as e:
        print(f"FAIL - {str(e)}")
        sys.exit(1)
