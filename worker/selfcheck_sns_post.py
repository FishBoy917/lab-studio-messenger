# -*- coding: utf-8 -*-
"""selfcheck_sns_post.py — mw_sns_post.py 자체 검증 (브라우저·네트워크 없이)."""
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_sns_post as S  # noqa: E402

fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


class FakeDB:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.sns_logs" in sql and "max((evidence->'post'->>'at')" in sql:
            return [{"last_at": None}]
        if "from public.sns_logs" in sql and "topic =" in sql:
            return [{"rows": self.rows}]
        return []


try:
    # classify_page 테스트
    check("classify_page login", 
          S.classify_page("https://threads.com/login", "로그인 하세요") == "needs_login")
    check("classify_page captcha", 
          S.classify_page("https://threads.com/challenge", "보안 확인") == "captcha")
    check("classify_page ok", 
          S.classify_page("https://threads.com/post", "게시할 내용") == "ok")

    # validate_draft 테스트
    daily_row = {"kind": "daily", "body": "좋은 내용입니다. 오늘은 원룸 창문 결로에 대해 이야기해볼까요? 겨울철 창문 관리는 어떻게 하시나요?", "link_url": ""}
    check("validate_draft daily ok", S.validate_draft(daily_row) == (True, ""))
    
    daily_row["body"] = "오늘은 창문 결로에 대해 이야기해볼게요. 제가 이 제품 써봤는데 정말 좋았어요. 여러분도 한번 써보시겠어요?"
    check("validate_draft daily 1st person", 
          S.validate_draft(daily_row) == (False, "first_person"))
    
    ad_row = {"kind": "ad", "body": "상품 소개입니다. 이 제품은 겨울철 창문 결로 방지에 도움을 줍니다. ※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 받습니다. 링크: https://example.com", "link_url": "https://example.com"}
    check("validate_draft ad ok", S.validate_draft(ad_row) == (True, ""))
    
    ad_row["body"] = "상품 소개입니다. 이 제품은 겨울철 창문 결로 방지에 도움을 줍니다. 자세한 내용은 아래 링크에서 확인하세요."
    check("validate_draft ad no disclosure", 
          S.validate_draft(ad_row) == (False, "no_disclosure"))

    # candidate_sql 테스트
    sql = S.candidate_sql("2026-12-20")
    check("candidate_sql run_date", "run_date" in sql and "2026-12-20" in sql)
    check("candidate_sql post_tries", "post_tries" in sql and "< 3" in sql)
    check("candidate_sql status", "status='draft'" in sql)

    # is_duplicate_topic 테스트
    db = FakeDB([{"rows": [1]}])
    check("is_duplicate_topic true", S.is_duplicate_topic(db, "중복", datetime.now()) is True)
    
    db = FakeDB()
    check("is_duplicate_topic false", S.is_duplicate_topic(db, "중복", datetime.now()) is False)

    # 상수 검증
    check("MIN_GAP_MIN", S.MIN_GAP_MIN == 5)
    check("MAX_TRIES", S.MAX_TRIES == 3)
    check("PROFILE_DIR", S.PROFILE_DIR == r"D:\LabStudio\chrome-sns-profile")

except Exception as e:
    check("run", False, f"{type(e).__name__}: {e}")

if fails:
    print("SELFCHECK FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK")
sys.exit(0)
