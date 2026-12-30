# -*- coding: utf-8 -*-
"""selfcheck_guidance_wiring.py — 퇴출 평가 지침(channel_guidance)이 실제 제작 입력으로 닿는지 잇는 GL 자체 점검 (2026-12-29).

DB·네트워크 없음(mock). 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
점검:
  A. GL-1 shop_script_fit_check — db 인자 · hint(db, ch, ("topic","meeting")) 프롬프트 끝 1줄 · 지침 없으면 원문 그대로 · 조회 실패에도 판정 계속 · guidance_injected
  B. GL-2 producer — shop_script_fit_check(..., db=db) 호출 · meta.guidance_injected(대본 프롬프트 실주입만 True)
  C. GL-3 handle_news — [MUSE_NEWS] 인계 JSON "guidance" = hint(db, ch, ("script",)) · evidence.guidance_injected
  D. GL-4 _news_instruction — 인계 guidance 가 있으면 [채널 지침] 1줄 · 없으면 기존 지시문 그대로
  E. GL-5 handle_ledger — ledger.evict_min_views · ledger.auto_private 설정 읽기 · 이상값 기본값(300·True) · auto_private off → skip_auto_private_off(전환 0 · 후보 기록)
"""
import inspect
import json
import os
import sys
import tempfile
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

from mw_core import KST  # noqa: E402

import mw_a1_meeting as MT  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_channel_guidance as CG  # noqa: E402
import mw_gemini as GM  # noqa: E402
import mw_moa_trigger as T  # noqa: E402
import mw_routine_handlers as H  # noqa: E402
import mw_settings as S  # noqa: E402

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# ====================================================================== A. GL-1 shop_script_fit_check 지침 주입
_GOOD_JSON = json.dumps({"result": "pass", "reasons": [], "checks": {
    "script_flow": {"pass": True, "reason": "ok"}, "hook3s": {"pass": True, "reason": "ok"},
    "photo_layout": {"pass": True, "reason": "ok"}, "season_fit": {"pass": True, "reason": "ok"}}}, ensure_ascii=False)
_CONF = {"key": "comma", "name": "쉼표의자리", "target": "20~30대 1인가구"}
_JOB = {"channel": "comma", "topic": "틈새 청소 브러시", "slot_key": "shopq-20261229-01"}
_SCRIPT = {"scenes": [{"text": "구석구석 안 닿았죠", "tts": "구석구석 손이 안 닿았죠?"}]}
_IMGS = ["/tmp/img1.jpg", "/tmp/img2.jpg"]
# 2026-12-29 WC-11(뮤즈 TASK-395 필수 확인 → v1.1): shop_script_fit_check 프롬프트에 [지금] 날짜·월 주입(_now_text)
_NOW_FIXED = "2026-12-29 06:00"
MT._now_text = lambda: _NOW_FIXED
_BASELINE = MT.SHOP_MEETING_PROMPT.format(
    channel_name="쉼표의자리", target="20~30대 1인가구", topic="틈새 청소 브러시", hook="(없음)", demand="(없음)",
    photo_desc="1번 img1.jpg, 2번 img2.jpg",
    script="1. 구석구석 안 닿았죠 | 구석구석 손이 안 닿았죠?", now_text=_NOW_FIXED)

_CAP = []


def _fake_gemini(model, persona, prompt):
    _CAP.append(prompt)
    return _GOOD_JSON


def _fake_groq(persona, prompt):
    _CAP.append(prompt)
    return _GOOD_JSON


_HINT_CALLS = []
_GUIDE = "[채널 지침 v2 · 2026-12-28 적용] · (회의) 배송비 포함 총결제액이 조인 자료에 있을 때만 통과"


def _hint_mode(mode):
    def _f(db, channel, scopes=("topic", "script", "meeting")):
        _HINT_CALLS.append((db, channel, tuple(scopes)))
        if mode == "raise":
            raise RuntimeError("guidance db down")
        return _GUIDE if mode == "yes" else ""
    return _f


check("A0 시그니처: shop_script_fit_check(db=None)", list(inspect.signature(MT.shop_script_fit_check).parameters)[-1] == "db"
      and inspect.signature(MT.shop_script_fit_check).parameters["db"].default is None)
check("A0-2 프롬프트에 현재 날짜·월 1줄 — [지금] {now_text} KST + ④ season_fit 기준",
      "[지금] 2026-12-29 06:00 KST — 이 날짜의 월·계절을 기준으로 판정한다." in _BASELINE
      and "④ season_fit — 위 [지금] 날짜의 월·계절에 어울리는 소재·사용 맥락인지 확인한다" in _BASELINE
      and "[지금] {now_text} KST" in MT.SHOP_MEETING_PROMPT)

_orig_hint = CG.hint
try:
    with patch.object(GM, "call_gemini", side_effect=_fake_gemini), \
         patch.object(GM, "call_groq", side_effect=_fake_groq):
        # A1 지침 있음 + db 있음 → 프롬프트 끝 1줄에 지침 · guidance_injected True
        _CAP.clear(); _HINT_CALLS.clear()
        CG.hint = _hint_mode("yes")
        fit = MT.shop_script_fit_check(_JOB, _CONF, _SCRIPT, _IMGS, "", db=object())
        check("A1 지침 주입: result pass", fit.get("result") == "pass", str(fit)[:120])
        check("A1 지침 주입: guidance_injected True", fit.get("guidance_injected") is True)
        check("A1 지침 주입: 기본 프롬프트 뒤에 붙음", bool(_CAP) and _CAP[0].startswith(_BASELINE), (_CAP[0][:80] if _CAP else ""))
        check("A1 지침 주입: 프롬프트 끝이 지침 문자열", bool(_CAP) and _CAP[0].endswith(_GUIDE) and "[채널 지침" in _CAP[0])
        check("A1 지침 주입: hint(db, comma, ('topic','meeting')) 호출",
              _HINT_CALLS[-1][1] == "comma" and _HINT_CALLS[-1][2] == ("topic", "meeting"), str(_HINT_CALLS[-1][1:]))

        # A2 지침 없음(hint "") → 프롬프트 원문 그대로
        _CAP.clear(); _HINT_CALLS.clear()
        CG.hint = _hint_mode("no")
        fit2 = MT.shop_script_fit_check(_JOB, _CONF, _SCRIPT, _IMGS, "", db=object())
        check("A2 지침 없음: 프롬프트 원문 그대로", _CAP and _CAP[0] == _BASELINE)
        check("A2 지침 없음: guidance_injected False", fit2.get("guidance_injected") is False and fit2.get("result") == "pass")

        # A3 db 없음 → hint 호출 0 · 프롬프트 원문 그대로
        _CAP.clear(); _HINT_CALLS.clear()
        CG.hint = _hint_mode("yes")
        fit3 = MT.shop_script_fit_check(_JOB, _CONF, _SCRIPT, _IMGS, "")
        check("A3 db 없음: hint 호출 0", len(_HINT_CALLS) == 0, str(_HINT_CALLS))
        check("A3 db 없음: 프롬프트 원문 그대로 · guidance_injected False",
              _CAP and _CAP[0] == _BASELINE and fit3.get("guidance_injected") is False)

        # A4 조회 예외 → 기존 판정 계속(차단 아님) · 프롬프트 원문 그대로
        _CAP.clear()
        CG.hint = _hint_mode("raise")
        fit4 = MT.shop_script_fit_check(_JOB, _CONF, _SCRIPT, _IMGS, "", db=object())
        check("A4 지침 조회 예외: 판정 계속(pass) · 원문 그대로",
              fit4.get("result") == "pass" and fit4.get("guidance_injected") is False and _CAP and _CAP[0] == _BASELINE,
              str(fit4)[:120])
finally:
    CG.hint = _orig_hint


# ====================================================================== B. GL-2 producer 호출부 · meta.guidance_injected
_psrc = inspect.getsource(P.produce_video)
check("B1 producer: shop_script_fit_check 호출에 db=db",
      'shop_script_fit_check(job, conf, script, custom_pre, str(job.get("hook") or ""), db=db)' in _psrc)
check("B2 producer: guidance_injected 정의(대본 프롬프트 실주입만 True · 뉴스·오늘의 한 장 False)",
      'job["guidance_injected"] = bool(_g) and not job.get("news_issue") and conf["key"] != "gakkeum"' in _psrc)
check("B3 producer: guidance_version 기록 유지", 'job["guidance_version"] = int((_ga or {}).get("version") or 0)' in _psrc
      and '"guidance_version": int(job.get("guidance_version") or 0)' in inspect.getsource(P.insert_review))
check("B4 meta.guidance_injected 기록", '"guidance_injected": bool(job.get("guidance_injected"))' in inspect.getsource(P.insert_review))
check("B5 회의 지침 실주입 기록(meeting_guidance_injected) — fit.guidance_injected → meta",
      'job["meeting_guidance_injected"] = bool(fit.get("guidance_injected"))' in _psrc
      and '"meeting_guidance_injected": bool(job.get("meeting_guidance_injected"))' in inspect.getsource(P.insert_review))


# ====================================================================== C. GL-3 handle_news [MUSE_NEWS] guidance
_LH_Q = [q for g, q in H.NEWS_QUERIES if g == "등대지기"]
_NOW_N = datetime(2026, 12, 29, 12, 30, tzinfo=KST)
_PUB_N = datetime(2026, 12, 29, 11, 30, tzinfo=KST)
_ORIG = {k: getattr(H, k) for k in ("_rss_items", "_llm", "_news_traffic", "_decode_gnews_url",
                                     "_news_article_text", "insert_reply", "ROUTINE_DIR", "STATE_DIR")}


def _rss(url, timeout=20):
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("q", [""])[0]
    if query != _LH_Q[0]:
        return []
    return [{"title": "기초연금 인상 논의 GL 복지 정책 변경 안내",
             "link": "https://news.google.com/rss/articles/gl-news-1", "published": _PUB_N,
             "summary": "", "source_url": ""}]


def _llm(persona, prompt, key=None, max_tokens=None):
    return "[등대지기] 겨울철 난방비 지원 확대 — 한파 대비 지원", "mock:llm"


class _NewsDB:
    def __init__(self):
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "insert into public.tasks" in sql:
            return [{"id": "gl-task-1"}]
        return []


def _run_news(hint_fn):
    tmp = Path(tempfile.mkdtemp(prefix="gl_news_"))
    H.ROUTINE_DIR = tmp
    H.STATE_DIR = tmp
    H._rss_items = _rss
    H._llm = _llm
    H._news_traffic = lambda db, cand, conf, now, mentions=0: {"passed": True, "channel": cand.get("channel")}
    H._decode_gnews_url = lambda link, timeout=15: ""
    H._news_article_text = lambda url, timeout=15: ""
    H.insert_reply = lambda *a, **k: None
    import mw_a1_meeting as M
    _orig_rpm = M.run_production_meeting
    M.run_production_meeting = lambda db, job, conf, day: {"result": "pass", "reasons": []}
    os.environ["NEWS_HANDOFF_ENABLED"] = "1"
    orig_hint2 = CG.hint
    CG.hint = hint_fn
    try:
        db = _NewsDB()
        out = H.handle_news({"db": db, "slot": {}, "slot_key": "news-1300",
                             "run_date": _NOW_N.date().isoformat(), "now": _NOW_N})
        return out, db.sqls
    finally:
        CG.hint = orig_hint2
        M.run_production_meeting = _orig_rpm
        os.environ.pop("NEWS_HANDOFF_ENABLED", None)


_NEWS_HINT_CALLS = []


def _news_hint_yes(db, channel, scopes=("topic", "script", "meeting")):
    _NEWS_HINT_CALLS.append((channel, tuple(scopes)))
    if "script" in tuple(scopes):
        return "[채널 지침 v1 · 2026-12-28 적용] · (대본) 핵심 사실 2개 이하"
    return ""


def _news_hint_no(db, channel, scopes=("topic", "script", "meeting")):
    _NEWS_HINT_CALLS.append((channel, tuple(scopes)))
    return ""


try:
    # C1 지침 있음 → 인계 JSON "guidance" + 마감 안내 1줄(05) · evidence.guidance_injected True
    _NEWS_HINT_CALLS.clear()
    _out1, _sql1 = _run_news(_news_hint_yes)
    _ins1 = "\n".join(s for s in _sql1 if "insert into public.tasks" in s)
    check("C1 뉴스 인계: status done", _out1.get("status") == "done", str(_out1.get("status")))
    check("C1 뉴스 인계: [MUSE_NEWS] JSON 에 \"guidance\" 실림",
          '"guidance": "[채널 지침 v1 · 2026-12-28 적용] · (대본) 핵심 사실 2개 이하"' in _ins1, _ins1[-200:])
    check("C1 뉴스 인계: hint(db, lighthouse, ('script',)) 호출",
          ("lighthouse", ("script",)) in _NEWS_HINT_CALLS, str(_NEWS_HINT_CALLS))
    check("C1 뉴스 인계: evidence.guidance_injected True", _out1.get("evidence", {}).get("guidance_injected") is True)
    check("C1 뉴스 인계: update(재기록)에도 guidance 유지",
          any('update public.tasks set description' in s and '"guidance": "[채널 지침 v1' in s for s in _sql1))
    # C2 지침 없음 → "guidance": "" (필드 유지 · 기존과 같음) · evidence False
    _out2, _sql2 = _run_news(_news_hint_no)
    _ins2 = "\n".join(s for s in _sql2 if "insert into public.tasks" in s)
    check("C2 뉴스 인계: 지침 없음 → \"guidance\": \"\"", '"guidance": ""' in _ins2, _ins2[-160:])
    check("C2 뉴스 인계: evidence.guidance_injected False", _out2.get("evidence", {}).get("guidance_injected") is False)
finally:
    for _k, _v in _ORIG.items():
        setattr(H, _k, _v)


# ====================================================================== D. GL-4 _news_instruction 지침 1줄
_dl = datetime(2026, 12, 29, 13, 30, tzinfo=KST)
_hand = {"channel": "lighthouse", "channel_name": "등대지기", "topic": "기초연금 인상 — 월 최대 34만 원",
         "slot_key": "news-1300", "run_date": "2026-12-29", "task_id": "gl-task-1",
         "keywords": ["기초연금"], "facts": ["2026년 기초연금은 월 최대 34만 원까지 지급된다."],
         "source": {"name": "보건복지부", "date": "2026-12-29", "url": "https://example.com/a"},
         "article_summary": "기초연금이 오른다.", "meeting": {"result": "pass"}}
_ins_none = T._news_instruction(_hand, _dl, "gl-task-1")
check("D1 지침 없음: [채널 지침] 줄 없음(기존 지시문 그대로)", "[채널 지침" not in _ins_none)
_hand_g = {**_hand, "guidance": "[채널 지침 v1 · 2026-12-28 적용] · (대본) 핵심 사실 2개 이하"}
_ins_g = T._news_instruction(_hand_g, _dl, "gl-task-1")
check("D2 지침 있음: [채널 지침] 1줄 + 지침 원문",
      "[채널 지침 — 지난 퇴출 영상 평가에서 나온 대본 기준" in _ins_g and _hand_g["guidance"] in _ins_g)
check("D3 지침 줄 위치: [기사 요약] 뒤 · [채널 규칙 요약] 앞",
      _ins_g.find("[기사 요약]") < _ins_g.find("[채널 지침") < _ins_g.find("[채널 규칙 요약]"))
check("D5 지침 줄에 '글자 수·형식은 채널 규칙 우선' 문구", "글자 수·형식은 아래 채널 규칙을 우선하고" in _ins_g)
_hand_blank = {**_hand, "guidance": "   "}
check("D4 공백 지침: 지침 없음과 같은 지시문", T._news_instruction(_hand_blank, _dl, "gl-task-1") == _ins_none)


# ====================================================================== E. GL-5 handle_ledger 설정 연결
_hsrc = inspect.getsource(H.handle_ledger)
check("E0 소스: get_setting ledger.evict_min_views 호출", 'get_setting(db, "ledger.evict_min_views", 300)' in _hsrc)
check("E0 소스: get_setting ledger.auto_private 호출", 'get_setting(db, "ledger.auto_private", True)' in _hsrc)
check("E0 소스: 하드코딩 views < 300 제거", "views < 300" not in _hsrc and "fviews >= 300" not in _hsrc
      and "views < evict_min_views" in _hsrc and "fviews >= evict_min_views" in _hsrc)
check("E0 소스: auto_private 꺼짐 분기", "elif not auto_private:" in _hsrc and 'rec["error"] = "skip_auto_private_off"' in _hsrc)

import mw_youtube_oauth as Y  # noqa: E402


class _LedgerDB:
    def __init__(self, settings=None, fail_settings=False):
        self.settings = settings or {}
        self.fail_settings = fail_settings
        self.sqls = []

    def q(self, sql):
        self.sqls.append(sql)
        if "from public.lab_settings" in sql:
            if self.fail_settings:
                raise RuntimeError("lab_settings down")
            rows = [{"key": k, "value": v} for k, v in self.settings.items()]
            return [{"rows": json.dumps(rows, ensure_ascii=False)}]
        return []


def _run_ledger(views, hours_old=90.0, settings=None, fail_settings=False, dur="PT20S", privacy="public"):
    now = datetime(2026, 12, 29, 4, 0, tzinfo=KST)
    pub = (now - timedelta(hours=hours_old)).strftime("%Y-%m-%dT%H:%M:%SZ")
    item = {"id": "vidGL", "snippet": {"title": "GL 테스트 영상", "publishedAt": pub},
            "statistics": {"viewCount": str(views), "commentCount": "1"},
            "status": {"privacyStatus": privacy}, "contentDetails": {"duration": dur}}
    fresh = {"id": "vidGL", "status": {"privacyStatus": privacy}, "snippet": {"publishedAt": pub},
             "statistics": {"viewCount": str(views)}}
    channels = [{"channel_id": "UCxxxxxxxxxxxxxxxxxxxxxx", "key": "comma", "name": "쉼표의자리"}]

    def fake_yt(resource, params, key):
        if resource == "playlistItems":
            return {"items": [{"contentDetails": {"videoId": "vidGL"}}]}
        return {"items": [item]}

    setpriv = []
    setpriv_fn = lambda *a, **k: setpriv.append(a)  # noqa: E731
    db = _LedgerDB(settings, fail_settings)
    S.clear_cache()
    with tempfile.TemporaryDirectory() as tmpdir, \
         patch.object(H, "ROUTINE_DIR", Path(tmpdir)), \
         patch.object(H, "_yt_key", return_value="k"), \
         patch.object(H, "_channels", return_value=channels), \
         patch.object(H, "_yt", side_effect=fake_yt), \
         patch.object(H, "_yt_video_status", return_value={"items": [fresh]}), \
         patch.object(H, "_yt_set_private", setpriv_fn), \
         patch.object(H, "insert_reply") as mock_reply, \
         patch("mw_evict_meeting.run_evict_review", return_value={"ok": True, "report_path": "/tmp/r.md",
                                                                  "merged": [], "moa": {}, "mark": {}}), \
         patch("mw_evict_meeting.enqueue_evict_eval", return_value={"ok": False}), \
         patch.object(Y, "get_access_token", return_value="t"), \
         patch.object(Y, "account_for_channel", return_value="acc"):
        out = H.handle_ledger({"db": db, "slot_key": "night-ledger-0400",
                               "run_date": "2026-12-29", "now": now})
    S.clear_cache()
    reply_text = ""
    if mock_reply.called and len(mock_reply.call_args.args) > 2:
        reply_text = str(mock_reply.call_args.args[2])
    return out, setpriv, reply_text, db.sqls


# E1 기본값(설정 없음): 300회 미만 → evict · 자동 비공개 1회
_o1, _sp1, _rp1, _ = _run_ledger(250)
_ev1 = _o1.get("evidence", {})
check("E1 기본값: min_views 300 · auto_private True", _ev1.get("min_views") == 300 and _ev1.get("auto_private") is True)
check("E1 기본값 250회 → 퇴출 후보 · 비공개 전환 1회", len(_ev1.get("evict") or []) == 1 and len(_sp1) == 1
      and (_ev1.get("evicted") or [{}])[0].get("ok") is True)
check("E1 알림 문구에 설정 기준 300회 표시", "300회 미만" in _rp1 and "자동 비공개 꺼짐" not in _rp1, _rp1[:120])

# E2 기본값: 350회 → 생존(퇴출 0 · 비공개 0)
_o2, _sp2, _, _ = _run_ledger(350)
check("E2 기본값 350회 → 생존 · 비공개 0", len(_o2.get("evidence", {}).get("evict") or []) == 0 and len(_sp2) == 0)

# E3 ledger.evict_min_views=200 → 250회 생존(기본 300이면 퇴출)
_o3, _sp3, _, _ = _run_ledger(250, settings={"ledger.evict_min_views": 200, "ledger.auto_private": True})
check("E3 min_views 200: 250회 생존(설정 반영)", _o3.get("evidence", {}).get("min_views") == 200
      and len(_o3.get("evidence", {}).get("evict") or []) == 0 and len(_sp3) == 0)

# E4 ledger.evict_min_views=500 → 400회 퇴출(기본 300이면 생존)
_o4, _sp4, _rp4, _ = _run_ledger(400, settings={"ledger.evict_min_views": 500})
check("E4 min_views 500: 400회 퇴출(설정 반영)", _o4.get("evidence", {}).get("min_views") == 500
      and len(_o4.get("evidence", {}).get("evict") or []) == 1 and len(_sp4) == 1 and "500회 미만" in _rp4)

# E5 ledger.auto_private=False → 비공개 전환 0 · 후보만 기록(skip_auto_private_off) · video_ledger 기록
_o5, _sp5, _rp5, _sql5 = _run_ledger(250, settings={"ledger.evict_min_views": 300, "ledger.auto_private": False})
_ev5 = _o5.get("evidence", {})
_rec5 = (_ev5.get("evicted") or [{}])[0]
check("E5 auto_private False: 비공개 전환 0", _ev5.get("auto_private") is False and len(_sp5) == 0)
check("E5 auto_private False: 후보 기록(ok False · skip_auto_private_off)",
      _rec5.get("ok") is False and _rec5.get("error") == "skip_auto_private_off", str(_rec5))
check("E5 auto_private False: video_ledger 기록에 skip_auto_private_off · evicted_at null",
      any("insert into public.video_ledger" in s and "skip_auto_private_off" in s and "null, 'skip_auto_private_off'" in s
          for s in _sql5), str([s for s in _sql5 if "video_ledger" in s])[:200])
check("E5 auto_private False: 퇴출 후보 목록엔 남음 · 알림에 자동 비공개 꺼짐 표시",
      len(_ev5.get("evict") or []) == 1 and "자동 비공개 꺼짐" in _rp5, _rp5[:160])

# E6 이상값(0·음수·문자) → 기본값 300 · auto_private 문자열 false/true 해석
for _bad in (0, -5, "abc", None):
    _o6, _, _, _ = _run_ledger(250, settings={"ledger.evict_min_views": _bad})
    check(f"E6 min_views 이상값 {_bad!r} → 기본 300", _o6.get("evidence", {}).get("min_views") == 300)

_o7, _sp7, _, _ = _run_ledger(250, settings={"ledger.auto_private": "false"})
check("E7 auto_private 문자열 'false' → 꺼짐(전환 0)", _o7.get("evidence", {}).get("auto_private") is False and len(_sp7) == 0)
_o8, _sp8, _, _ = _run_ledger(250, settings={"ledger.auto_private": "true"})
check("E7 auto_private 문자열 'true' → 켜짐(전환 1)", _o8.get("evidence", {}).get("auto_private") is True and len(_sp8) == 1)

# E8 설정 조회 실패 → 기본값(300·True)으로 계속
_o9, _sp9, _, _ = _run_ledger(250, fail_settings=True)
check("E8 설정 조회 실패: 기본값 300·True 로 계속", _o9.get("status") == "done"
      and _o9.get("evidence", {}).get("min_views") == 300 and _o9.get("evidence", {}).get("auto_private") is True
      and len(_sp9) == 1, str(_o9.get("evidence", {}).get("min_views")))

# E9 롱폼: D+14 전 watch · D+14 뒤 300회 미만 퇴출(길이 기준 유지)
_o10, _sp10, _, _ = _run_ledger(100, hours_old=100, dur="PT240S")
check("E9 롱폼 D+14 전 → 관찰(watch) · 퇴출 0", len(_o10.get("evidence", {}).get("evict") or []) == 0 and len(_sp10) == 0)
_o11, _sp11, _, _ = _run_ledger(100, hours_old=400, dur="PT240S")
check("E9 롱폼 D+14 뒤 100회 → 퇴출 · 비공개 1회", len(_o11.get("evidence", {}).get("evict") or []) == 1 and len(_sp11) == 1)


if fails:
    print("FAIL · %d / %d" % (len(fails), len(CHECKED)))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("SELFCHECK OK %d/%d · exit 0" % (len(CHECKED), len(CHECKED)))
sys.exit(0)
