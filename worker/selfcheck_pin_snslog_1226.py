# -*- coding: utf-8 -*-
"""selfcheck_pin_snslog_1226.py — 자잘한 오류 2종 소패치 자체점검 (2026-12-26)

DB·네트워크 없음. `python selfcheck_pin_snslog_1226.py` → SELFCHECK OK n/n · exit 0 / 실패 FAIL · exit 1.
점검 범위
  PIN-1   worker/mw_youtube_pin.py — 눈깜빡 자동 핀 comment_not_found 원인 2가지
           ① 유튜브가 이모지(👀·📌)를 이미지로 그려 innerText 에서 빠짐 → 이모지·기호 제거 정규화 부분문자열 매칭
           ② Locator.wait() 없음(AttributeError 가 except:pass 로 삼켜짐) → wait_for()
  SNSLOG  worker/mw_pipeline_track.py — sns_logs 고정댓글(pinned_comment) 행이 SNS 단계를 오염시키지 않게 Threads·Instagram 만 집계
          sql/2026-12-26_0600_sns_logs_source_p2_upload.sql — sns_logs.source CHECK 에 'p2_upload' 추가
"""
import os
import sys
from pathlib import Path
from datetime import datetime

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import mw_youtube_pin as PIN  # noqa: E402
import mw_pipeline_track as T  # noqa: E402

fails = []
passed = 0
total = 0


def check(name, ok, detail=""):
    global passed, total
    total += 1
    if ok:
        passed += 1
    else:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


PIN_SRC = (ROOT / "worker" / "mw_youtube_pin.py").read_text(encoding="utf-8")
PT_SRC = (ROOT / "worker" / "mw_pipeline_track.py").read_text(encoding="utf-8")
UP_SRC = (ROOT / "worker" / "mw_upload.py").read_text(encoding="utf-8")
SQL_FILE = ROOT / "sql" / "2026-12-26_0600_sns_logs_source_p2_upload.sql"
SQL_SRC = SQL_FILE.read_text(encoding="utf-8") if SQL_FILE.exists() else ""

# ====================================================================== PIN A — 이모지·기호 제거 정규화
# 실전 실패 댓글 2건의 원문(2026-12-25~26 실측 · reports/… 미완료-3종 증빙)
HEAD_1 = "What did you see first? 👀\nI found a little illusion cube that does this in real life — link in channel profile (bio) 👆\n(affiliate link) #ad"
PAGE_1 = "눈깜빡\n2시간 전\nWhat did you see first? \nI found a little illusion cube that does this in real life — link in channel profile (bio) \n(affiliate link) #ad\n좋아요 12\n답글"
HEAD_2 = "📌 Stare at this for 15 seconds! …\nFollow for more"
PAGE_2 = "눈깜빡\n1일 전\nStare at this for 15 seconds! …\nFollow for more\n좋아요 3"

check("1 _flat_match_key: 이모지·물음표를 빼고 소문자로 — 'What did you see first? 👀'",
      PIN._flat_match_key("What did you see first? 👀") == "what did you see first",
      repr(PIN._flat_match_key("What did you see first? 👀")))
check("2 _comment_match_key: text_head 첫 줄 기준(뒤 줄 무시) — 이모지 제거",
      PIN._comment_match_key(HEAD_1) == "what did you see first", repr(PIN._comment_match_key(HEAD_1)))
check("3 실전 1(6E_Zj4opmLM): 이모지가 빠진 페이지 innerText 에서도 부분문자열 일치",
      PIN._comment_match_key(HEAD_1) in PIN._flat_match_key(PAGE_1),
      PIN._comment_match_key(HEAD_1) + " ∉ " + PIN._flat_match_key(PAGE_1)[:60])
check("4 실전 2(Ncbtuh0KKmk): 📌 로 시작하는 줄 — 이모지 제거 후 일치",
      PIN._comment_match_key(HEAD_2) == "stare at this for 15 seconds"
      and PIN._comment_match_key(HEAD_2) in PIN._flat_match_key(PAGE_2),
      PIN._comment_match_key(HEAD_2))
check("5 한글 + 이모지 댓글도 같은 규칙",
      PIN._comment_match_key("👀 첫 번째로 뭐가 보이세요?\n정답은 댓글에") == "첫 번째로 뭐가 보이세요"
      and PIN._comment_match_key("👀 첫 번째로 뭐가 보이세요?") in PIN._flat_match_key("첫 번째로 뭐가 보이세요? "))
check("6 다른 댓글 문구는 매칭 안 됨(오탐 방지)",
      PIN._comment_match_key(HEAD_1) not in PIN._flat_match_key("전혀 다른 댓글입니다 Stare at this for 15 seconds"))
check("7 이모지만 있는 text_head → 빈 키(6자 미만 → 매칭 시도 안 함)",
      PIN._comment_match_key("👀📌🔥") == "" and len(PIN._comment_match_key("👀📌🔥")) < 6)
check("8 비교 키 길이 상한 60자",
      len(PIN._comment_match_key("a" * 200)) <= 60)
check("9 공백·줄바꿈 정리 · 대소문자 무시 · 가운데 이모지",
      PIN._flat_match_key("A  B\nC") == "a b c" and PIN._flat_match_key("Hello 👀 world") == "hello world")
check("10 _thread_locator: 정규화 키가 6자 이상일 때만 filter(has_text=key) — 원문(이모지 포함) 아님",
      'key = _comment_match_key(text_head)' in PIN_SRC and "hit = loc.filter(has_text=key)" in PIN_SRC
      and "if len(key) >= 6:" in PIN_SRC)

# ====================================================================== PIN B — 페이지 본문 내부 검색 경로(파이썬 루프)
class _EmptyLoc:
    def count(self):
        return 0

    @property
    def first(self):
        return None


class _ThreadFake:
    def __init__(self, text):
        self._text = text

    def inner_text(self, timeout=0):
        return self._text


class _LoopLoc:
    def __init__(self, texts):
        self.texts = texts

    def filter(self, **kw):
        return _EmptyLoc()          # filter(has_text) 가 0건인 상황(실전 재현) → 파이썬 루프가 이어서 찾는다

    def count(self):
        return len(self.texts)

    def nth(self, i):
        return _ThreadFake(self.texts[i])


class _LoopPage:
    def __init__(self, texts):
        self.loc = _LoopLoc(texts)

    def locator(self, sel):
        return self.loc


class _FastLoc:
    def __init__(self):
        self.asked = []

    def filter(self, **kw):
        self.asked.append(kw.get("has_text", ""))
        return self

    def count(self):
        return 1

    @property
    def first(self):
        return "FAST_HIT"


class _FastPage:
    def __init__(self):
        self.loc = _FastLoc()

    def locator(self, sel):
        return self.loc


_fp = _FastPage()
_r_fast = PIN._thread_locator(_fp, "", HEAD_1)
check("11 _thread_locator 빠른 경로: filter(has_text=…) 에 이모지 뺀 정규화 키를 넘긴다",
      _r_fast == "FAST_HIT" and _fp.loc.asked and _fp.loc.asked[0] == "what did you see first",
      str(_fp.loc.asked))
_r_loop = PIN._thread_locator(_LoopPage([PAGE_1, "다른 댓글 글"]), "", HEAD_1)
check("12 _thread_locator 본문 루프 경로: filter 0건이어도 innerText 정규화 부분문자열로 찾는다",
      isinstance(_r_loop, _ThreadFake) and _r_loop._text == PAGE_1)
_r_none = PIN._thread_locator(_LoopPage(["전혀 다른 댓글", "또 다른 댓글"]), "", HEAD_1)
check("13 _thread_locator: 일치하는 댓글이 없으면 None(comment_not_found → 수동 폴백)",
      _r_none is None)
_r_emoji = PIN._thread_locator(_LoopPage([PAGE_1]), "", "👀📌🔥")
check("14 _thread_locator: 이모지만 있는 text_head 는 매칭 시도 없이 None",
      _r_emoji is None)

# ====================================================================== PIN C — Locator.wait → wait_for
check("15 PIN: Locator.wait() 없음 제거 · wait_for(timeout=15000) 로 교체",
      ".wait(timeout=15000)" not in PIN_SRC and ".wait_for(timeout=15000)" in PIN_SRC)
check("16 PIN: wait_for 호출은 기존 try/except 안에 그대로(대기 실패해도 진행)",
      "page.locator(\"h1, ytd-watch-metadata\").first.wait_for(timeout=15000)" in PIN_SRC
      and "except Exception:  # noqa: BLE001" in PIN_SRC)
check("17 PIN: comment_id 앵커 우선 경로 유지 · 비대상 채널 조기 반환 유지",
      "#comment-{comment_id}" in PIN_SRC
      and PIN.pin_comment_in_studio("comma", "vid123") == {"ok": False, "reason": "not_target_channel"})
pin_fn_src = PIN_SRC[PIN_SRC.find("def _thread_locator"):PIN_SRC.find("def _is_pinned")]
check("18 PIN: _thread_locator 안에서 본문 루프가 inner_text(timeout=3000) 로 최대 60개 스레드를 본다",
      "_flat_match_key(thread.inner_text(timeout=3000))" in pin_fn_src and "min(loc.count(), 60)" in pin_fn_src)

# ====================================================================== SNSLOG A — pipeline_track SNS 단계 오염 차단
RID = "170c9910-7f77-4a9d-b388-ccc78d271178"
ROW = {"id": RID, "channel": "commafinds", "title": "UGREEN v2 무선마우스",
       "upload_status": "uploaded", "upload_video_id": "whFcswDpRMM",
       "upload_url": "https://www.youtube.com/shorts/whFcswDpRMM", "uploaded_at": "2026-12-25 09:10:00+00",
       "meta": {"link": "https://s.click.aliexpress.com/e/_c37zEXPc",
                "publish_at": "2026-12-25T18:11:55+09:00", "pinned_status": "posted",
                "comment_id": "Ugxx640g9_yKFB-Q8G54AaABAg", "pinned_at": "2026-12-25T18:13:16+09:00"}}
_now = datetime(2026, 12, 26, 5, 0, 0, tzinfo=T.KST)
SNS_TH = {"id": "t1", "platform": "threads", "status": "posted", "topic": "ugreen",
          "posted_url": "https://www.threads.com/@alzzajikgu/post/x", "created_at": "2026-12-25 09:35:16+00",
          "evidence": {"video_id": "whFcswDpRMM", "post": {"at": "2026-12-25T18:35:16+09:00"}}}
SNS_IG = {"id": "i1", "platform": "instagram", "status": "posted", "topic": "ugreen",
          "posted_url": "https://www.instagram.com/reel/x", "created_at": "2026-12-25 09:40:00+00",
          "evidence": {"video_id": "whFcswDpRMM", "post": {"at": "2026-12-25T18:40:00+09:00"}}}
# 2026-12-26 SNSLOG: SQL 적용 뒤 mw_upload.post_due_pinned_comments 가 넣는 행 모양
SNS_YT_PIN = {"id": "y1", "platform": "youtube", "status": "posted", "topic": "whFcswDpRMM · UGREEN v2 무선마우스",
              "posted_url": "https://www.youtube.com/shorts/whFcswDpRMM", "created_at": "2026-12-25 09:13:20+00",
              "evidence": {"mp4_review_id": RID, "video_id": "whFcswDpRMM",
                           "comment_id": "Ugxx640g9_yKFB-Q8G54AaABAg", "model": "template"}}

_r_sns = T.stage_records(ROW, {}, [SNS_TH, SNS_IG, SNS_YT_PIN], now=_now)
_sns_plats = sorted(r["platform"] for r in _r_sns if r["stage"] == "sns")
check("19 pipeline_track: youtube 고정댓글 행이 있어도 SNS 단계 행은 threads·instagram 2개뿐",
      _sns_plats == ["instagram", "threads"], str(_sns_plats))
check("20 pipeline_track: threads·instagram 모두 성공 → ok True · 증거 URL 유지(유튜브 행 영향 0)",
      all(r["ok"] is True for r in _r_sns if r["stage"] == "sns")
      and {r["platform"]: r["evidence_url"] for r in _r_sns if r["stage"] == "sns"}
      == {"threads": SNS_TH["posted_url"], "instagram": SNS_IG["posted_url"]})
_r_yt_only = T.stage_records(ROW, {}, [SNS_YT_PIN], now=_now)
_yt_sns = [r for r in _r_yt_only if r["stage"] == "sns"]
check("21 pipeline_track: 고정댓글 행만 있으면 'SNS 게시 기록 없음'(X) 1행 — 가짜 O 금지",
      len(_yt_sns) == 1 and _yt_sns[0]["platform"] == "" and _yt_sns[0]["ok"] is False
      and _yt_sns[0]["detail"]["note"] == "SNS 게시 기록 없음", str(_yt_sns)[:160])
_r_ig_only = T.stage_records(ROW, {}, [SNS_TH, SNS_YT_PIN], now=_now)
check("22 pipeline_track: threads 만 있고 instagram 없을 때 youtube 행이 빠져도 두 행 X · 사유 그대로",
      sorted(r["platform"] for r in _r_ig_only if r["stage"] == "sns") == ["instagram", "threads"]
      and all(r["ok"] is False for r in _r_ig_only if r["stage"] == "sns")
      and all("threads OK / instagram 미게시(기록 없음)" == r["detail"]["note"]
              for r in _r_ig_only if r["stage"] == "sns"))
check("23 pipeline_track: SNS 단계 플랫폼 화이트리스트(threads·instagram) 코드 반영",
      'if p not in ("threads", "instagram"):' in PT_SRC
      and "2026-12-26 SNSLOG" in PT_SRC)

# ====================================================================== SNSLOG B — SQL CHECK · 기록자 정합
check("24 SQL: sns_logs_source_check 를 'p2_upload' 포함 5종으로 다시 건다(멱등 drop if exists)",
      SQL_FILE.exists() and "drop constraint if exists sns_logs_source_check" in SQL_SRC
      and "check (source in ('routine','followup','test','manual','p2_upload'))" in SQL_SRC)
check("25 SQL: 되돌리기·확인 쿼리 주석 포함 · 원래 4종 값 보존",
      "되돌리기" in SQL_SRC and "pg_get_constraintdef" in SQL_SRC
      and "'routine'" in SQL_SRC and "'followup'" in SQL_SRC and "'test'" in SQL_SRC and "'manual'" in SQL_SRC)
check("26 기록자↔CHECK 정합: mw_upload 고정댓글 기록 source='p2_upload' 가 SQL 허용 목록에 있다",
      'lit("p2_upload")' in UP_SRC and "'p2_upload'" in SQL_SRC
      and 'lit("pinned_comment")' in UP_SRC and 'lit("youtube")' in UP_SRC)
check("27 mw_upload: sns_logs insert 실패가 고정댓글 게시를 되돌리지 않는 기존 try/except 유지",
      "sns_logs 고정댓글 기록 실패" in UP_SRC and "insert into public.sns_logs" in UP_SRC)

if fails:
    print("FAIL ·", len(fails), "/", total)
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {passed}/{total} · exit 0")
