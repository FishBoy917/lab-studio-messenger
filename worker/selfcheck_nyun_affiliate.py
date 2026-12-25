# -*- coding: utf-8 -*-
"""selfcheck_nyun_affiliate.py — 눈깜빡 글로벌 제휴 자동화(blinked · Link in bio · Studio 자동 고정) 자체 점검 (2026-12-25 NY-A).

DB·네트워크 없음 — 설정 상수 · 순수 함수 · 가짜 DB로 발급/가드 경로만 확인한다.
통과 → SELFCHECK OK N/N · exit 0, 실패 → FAIL · exit 1
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


import mw_channel_config as C  # noqa: E402
import mw_upload as U  # noqa: E402
import mw_affiliate_link as AL  # noqa: E402
import mw_pipeline_track as PT  # noqa: E402
import mw_youtube_pin as PIN  # noqa: E402

NYUN_LINK = "https://s.click.aliexpress.com/e/_c45jDntY"
PIN_TEXT = ("What did you see first? 👀\n"
            "I found a little illusion cube that does this in real life — link in channel profile (bio) 👆\n"
            "(affiliate link) #ad")

# ---------------------------------------------------------------- 1) 설정 상수
conf = C.nyun_affiliate_conf()
check("affiliate config enabled", conf.get("enabled") is True)
check("tracking_id blinked", conf.get("tracking_id") == "blinked")
check("default_link blinked URL", conf.get("default_link") == NYUN_LINK)
check("product id", conf.get("product_id") == "1005009580206114")
check("disclosure #ad", conf.get("disclosure") == "(affiliate link) #ad")
check("desc disclosure English + #ad", "affiliate" in C.nyun_description_disclosure().lower()
      and "#ad" in C.nyun_description_disclosure() and "http" not in C.nyun_description_disclosure())
check("pinned_comment exact verified text", C.nyun_pinned_comment() == PIN_TEXT)
check("pinned has no raw URL", "http" not in C.nyun_pinned_comment() and "s.click" not in C.nyun_pinned_comment())
check("auto_pin True", conf.get("auto_pin") is True)
check("helper link == default", C.nyun_affiliate_link() == NYUN_LINK)
check("helper tracking == blinked", C.nyun_affiliate_tracking_id() == "blinked")

# env override
os.environ["BLINK_AFFILIATE_ENABLED"] = "0"
check("env disable", C.nyun_affiliate_enabled() is False)
del os.environ["BLINK_AFFILIATE_ENABLED"]
os.environ["BLINK_AFFILIATE_URL"] = "https://s.click.aliexpress.com/e/_OVERRIDE"
os.environ["BLINK_AFFILIATE_TRACKING_ID"] = "blinked2"
check("env url override", C.nyun_affiliate_link() == "https://s.click.aliexpress.com/e/_OVERRIDE")
check("env tracking override", C.nyun_affiliate_tracking_id() == "blinked2")
del os.environ["BLINK_AFFILIATE_URL"]
del os.environ["BLINK_AFFILIATE_TRACKING_ID"]
check("env restored", C.nyun_affiliate_link() == NYUN_LINK and C.nyun_affiliate_tracking_id() == "blinked")

# ---------------------------------------------------------------- 2) 눈깜빡 행 판정 · 설명란 · 고정댓글
nyun_row = {"id": "11111111-1111-1111-1111-111111111111", "channel": "nyunkkambbak",
            "title": "Stare at this for 15 seconds! Mind blowing illusion test", "format": "shorts", "meta": {}}
check("is_nyun_affiliate nyun", U.is_nyun_affiliate(nyun_row) is True)
check("is_nyun_affiliate excludes other channels",
      all(U.is_nyun_affiliate({"channel": ch, "meta": {}}) is False
          for ch in ("comma", "commafinds", "vector", "lighthouse", "gakkeum")))
check("is_longform_row shorts False", U.is_longform_row(nyun_row) is False)
check("is_longform_row channel gate (v1.2)",
      U.is_longform_row({"channel": "nyunkkambbak", "format": "longform", "meta": {}}) is True
      and all(U.is_longform_row({"channel": ch, "format": "longform", "meta": {"longform": True}}) is False
              for ch in ("comma", "commafinds", "vector", "lighthouse", "gakkeum")))

payload = U.build_upload_payload(nyun_row)
desc = str((payload.get("snippet") or {}).get("description") or "")
lines = desc.splitlines()
check("nyun description first line English disclosure", lines and lines[0] == C.nyun_description_disclosure())
check("nyun description includes blinked link", NYUN_LINK in desc)
check("nyun payload validates English", U.validate_payload(payload, english=True) == [], str(U.validate_payload(payload, english=True)))
check("nyun tags unchanged (shorts kept for short form)", "shorts" in (payload["snippet"].get("tags") or []))
check("nyun hashtags keep #shorts for short", "#shorts" in desc)
check("nyun pinned comment exact", U.build_pinned_comment(nyun_row) == PIN_TEXT)
ptxt, pmodel = U.build_pinned_for_upload(nyun_row)
check("nyun pinned bypasses LLM copywriter", ptxt == PIN_TEXT and pmodel == "template", pmodel)

# 다른 채널 무변경 — 쉼표 직구템(commafinds) 캐비넷 제휴 행
cf_row = {"id": "22222222-2222-2222-2222-222222222222", "channel": "commafinds", "title": "직구템",
          "format": "shorts",
          "meta": {"cabinet": {"detail": {"commerce_mode": "affiliate"}},
                   "link": "https://s.click.aliexpress.com/e/_CFTEST"}}
check("commafinds is_nyun_affiliate False", U.is_nyun_affiliate(cf_row) is False)
cf_payload = U.build_upload_payload(cf_row)
cf_first = str(cf_payload["snippet"]["description"]).splitlines()[0]
check("commafinds desc first line stays Korean disclosure", "알리익스프레스" in cf_first and cf_first != C.nyun_description_disclosure())
cf_pin = U.build_pinned_comment(cf_row)
check("commafinds pinned stays existing template", "📌" in cf_pin and "쉼표 직구템" not in "" and cf_pin != PIN_TEXT)

# env OFF → 눈깜빡도 일반 경로
os.environ["BLINK_AFFILIATE_ENABLED"] = "0"
off_payload = U.build_upload_payload(nyun_row)
off_first = str(off_payload["snippet"]["description"]).splitlines()[0]
check("env off -> nyun no disclosure", off_first == "Stare at this for 15 seconds! Mind blowing illusion test")
check("env off -> is_nyun_affiliate False", U.is_nyun_affiliate(nyun_row) is False)
off_pin = U.build_pinned_comment(nyun_row)
check("env off -> pinned uses existing info_tail", off_pin.startswith("📌") and off_pin != PIN_TEXT and "Every illusion here" in off_pin)
del os.environ["BLINK_AFFILIATE_ENABLED"]

# ---------------------------------------------------------------- 3) 제휴 링크 가드(nyun)
saved_mode = os.environ.get("LAB_UPLOAD_MODE")
os.environ["LAB_UPLOAD_MODE"] = "live"
check("nyun guard passes default blinked link", U.affiliate_link_guard(nyun_row) == "")
os.environ["BLINK_AFFILIATE_URL"] = "https://www.aliexpress.com/item/1005009580206114.html"
bad = U.affiliate_link_guard(nyun_row)
check("nyun guard blocks non-affiliate URL", "제휴 링크 발급 미확인" in bad and "원본 비제휴 URL 게시 금지" in bad, bad[:80])
os.environ["LAB_UPLOAD_MODE"] = "dry"
check("nyun guard skips in dry-run validation", U.affiliate_link_guard(nyun_row, upload_validation=True) == "")
del os.environ["BLINK_AFFILIATE_URL"]
if saved_mode is None:
    os.environ.pop("LAB_UPLOAD_MODE", None)
else:
    os.environ["LAB_UPLOAD_MODE"] = saved_mode

# ---------------------------------------------------------------- 4) ensure_affiliate_link(nyun)
class FakeDB:
    def __init__(self):
        self.sqls = []

    def q(self, sql, *a, **k):
        self.sqls.append(sql)
        return [{"id": "11111111-1111-1111-1111-111111111111"}]


os.environ["LAB_UPLOAD_MODE"] = "dry"
check("ensure dry-run -> no DB write", U.ensure_affiliate_link(FakeDB(), dict(nyun_row)) is None)
os.environ["LAB_UPLOAD_MODE"] = "live"
fdb = FakeDB()
row_live = dict(nyun_row)
row_live["meta"] = {}
res = U.ensure_affiliate_link(fdb, row_live)
check("ensure live -> saves default blinked link", res is None and (row_live.get("meta") or {}).get("link") == NYUN_LINK
      and any("update public.mp4_reviews" in s and NYUN_LINK in s for s in fdb.sqls), str(res))

# meta.link 가 원본 상품 URL → blinked 트래킹ID 로 resolve 호출
calls = []
orig_resolve = AL.resolve
AL.resolve = lambda url, **kw: (calls.append((url, kw)) or
                                {"ok": True, "affiliate_url": "https://s.click.aliexpress.com/e/_GEN2", "method": "api"})
row_raw = dict(nyun_row)
row_raw["meta"] = {"link": "https://www.aliexpress.com/item/1005009580206114.html"}
fdb2 = FakeDB()
res2 = U.ensure_affiliate_link(fdb2, row_raw)
check("ensure raw URL -> resolve with blinked tracking id",
      res2 is None and calls and calls[0][1].get("tracking_id") == "blinked"
      and calls[0][1].get("channel") == "nyunkkambbak"
      and (row_raw.get("meta") or {}).get("link") == "https://s.click.aliexpress.com/e/_GEN2", str(calls[:1]))
AL.resolve = lambda url, **kw: {"ok": False, "reason": "api_not_configured"}
row_bad = dict(nyun_row)
row_bad["meta"] = {"link": "https://www.aliexpress.com/item/1005009580206114.html"}
res3 = U.ensure_affiliate_link(FakeDB(), row_bad)
check("ensure resolve fail -> skip(안전 중단)",
      isinstance(res3, dict) and res3.get("ok") is False and res3.get("skip") is True
      and "눈깜빡 제휴 링크 발급 실패" in str(res3.get("reason")), str(res3)[:120])
AL.resolve = orig_resolve
if saved_mode is None:
    os.environ.pop("LAB_UPLOAD_MODE", None)
else:
    os.environ["LAB_UPLOAD_MODE"] = saved_mode

# ---------------------------------------------------------------- 5) mw_affiliate_link tracking id
os.environ["ALIEXPRESS_TRACKING_ID_NYUNKKAMBBAK"] = "blinked_env"
check("ali_tracking_id per-channel env", AL.ali_tracking_id("nyunkkambbak") == "blinked_env")
del os.environ["ALIEXPRESS_TRACKING_ID_NYUNKKAMBBAK"]
check("ali_tracking_id global unchanged", AL.ali_tracking_id() == AL._env("ALIEXPRESS_TRACKING_ID") or "default")
src_al = read("worker/mw_affiliate_link.py")
check("resolve accepts tracking_id", "def resolve(url: str, channel: str = \"\", db=None, runner=None, today=None, now=None, tracking_id: str = \"\") -> dict:" in src_al)
check("_ali_api sends tracking_id", "\"tracking_id\": str(tracking_id or \"\").strip() or ali_tracking_id()" in src_al)
check("_generate_once passes tracking_id", "_generate_once(src, platform, mode, runner=runner, tracking_id=tid)" in src_al)

# ---------------------------------------------------------------- 6) pipeline_track TRACK_PREFIX
check("TRACK_PREFIX nyunkkambbak aliexpress", PT.TRACK_PREFIX.get("nyunkkambbak") == "https://s.click.aliexpress.com/")
check("TRACK_PREFIX comma unchanged", PT.TRACK_PREFIX.get("comma") == "https://link.coupang.com/")
check("TRACK_PREFIX commafinds unchanged", PT.TRACK_PREFIX.get("commafinds") == "https://s.click.aliexpress.com/")
check("nyun tracking link recognized", PT._is_tracking_link_for("nyunkkambbak", NYUN_LINK) is True)
check("nyun rejects coupang link", PT._is_tracking_link_for("nyunkkambbak", "https://link.coupang.com/a/xyz") is False)
check("CHANNEL_LABEL nyunkkambbak", PT.CHANNEL_LABEL.get("nyunkkambbak") == "눈깜빡")
check("reconcile still shopping-only", "where channel in ('comma','commafinds')" in read("worker/mw_pipeline_track.py"))

# ---------------------------------------------------------------- 7) YouTube Studio 자동 고정(눈깜빡만)
check("pin auto only nyunkkambbak", PIN.AUTO_PIN_CHANNELS == ("nyunkkambbak",))
check("pin _can_auto_pin nyun", PIN._can_auto_pin("nyunkkambbak") is True and PIN._can_auto_pin("comma") is False)
check("pin non-target channel rejected", PIN.pin_comment_in_studio("comma", "vid123") == {"ok": False, "reason": "not_target_channel"})
saved_prof = PIN.PROFILE_DIR
PIN.PROFILE_DIR = str(ROOT / "__no_such_profile_dir__")
check("pin no profile -> profile_missing", PIN.pin_comment_in_studio("nyunkkambbak", "vid123", "cid").get("reason") == "profile_missing")
PIN.PROFILE_DIR = saved_prof
check("pin has check_login cli", "def check_login()" in read("worker/mw_youtube_pin.py"))
pin_src = read("worker/mw_youtube_pin.py")
check("pin profile env priority + OS default", "def _default_profile_dir() -> str:" in pin_src
      and 'env = str(os.environ.get("LAB_YT_STUDIO_PROFILE_DIR") or "").strip()' in pin_src
      and 'if os.name == "nt":' in pin_src and 'return str(Path.home() / ".config" / "lab-studio" / "chrome-yt-studio-profile")' in pin_src)
check("pin PROFILE_DIR from helper", "PROFILE_DIR = _default_profile_dir()" in pin_src)

# ---------------------------------------------------------------- 8) 연결 지점(소스 정적)
up_src = read("worker/mw_upload.py")
check("post_due_pinned_comments selects format", "coalesce(format,'shorts') as format, title, slot_key, upload_video_id" in up_src)
check("pin hook gated by nyunkkambbak + enabled + auto_pin (v1.2)",
      'if ch == "nyunkkambbak" and nyun_affiliate_enabled() and bool(nyun_affiliate_conf().get("auto_pin")):' in up_src
      and "from mw_youtube_pin import pin_comment_in_studio" in up_src)
check("pin fallback manual_required", '"pin_status": "pinned" if pin_result.get("ok") else "manual_required"' in up_src)
check("pin result stored in meta", '"pin_result": pin_result' in up_src)
check("pinned for nyun bypasses LLM", "if is_nyun_affiliate(row) or is_longform_row(row):" in up_src)
check("upload_review longform /watch URL", 'f"https://www.youtube.com/watch?v={video_id}" if is_longform_row(row)' in up_src)
follow_src = read("worker/mw_a1_followup.py")
check("_run_approved selects format", "select id::text as id, channel, coalesce(format,'shorts') as format, channel_name" in follow_src)

if fails:
    print("FAIL ·", len(fails), "/", len(CHECKED))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")
