# -*- coding: utf-8 -*-
"""selfcheck_longform.py — 눈깜빡 롱폼 자동 컴필레이션(누적 ≥ 480초 자동 감지 · 중복 방지 · 챕터 · 롱폼 업로드 분기) 자체 점검 (2026-12-25 NY-B).

DB·네트워크·ffmpeg 렌더 없음 — 설정 · 순수 함수(편성/챕터/제목/설명) · 가짜 DB로 트리거 경로만 확인한다.
통과 → SELFCHECK OK N/N · exit 0, 실패 → FAIL · exit 1
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts"))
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
import mw_routine_handlers as H  # noqa: E402
import longform_compiler as LC  # noqa: E402

# ---------------------------------------------------------------- 1) 설정
lf = C.nyun_longform_conf()
check("longform enabled", lf.get("enabled") is True)
check("threshold 480 sec", int(lf.get("min_clip_seconds")) == 480)
check("min views 1000", int(lf.get("min_views")) == 1000)
check("clip min sec 15", float(lf.get("clip_min_sec")) == 15)
check("intro/outro 12", float(lf.get("intro_sec")) == 12.0 and float(lf.get("outro_sec")) == 12.0)
check("title card 3.0", float(lf.get("title_card_sec")) == 3.0)
check("1920x1080 30fps -14 LUFS", (lf.get("width"), lf.get("height"), lf.get("fps"), lf.get("lufs")) == (1920, 1080, 30, -14))
check("longform hashtags no #shorts", "#shorts" not in " ".join(lf.get("hashtags") or []))
check("longform tags no shorts", "shorts" not in [str(t).lower() for t in (lf.get("tags") or [])])
check("chart_names 14", len(lf.get("chart_names") or {}) == 14)
check("english voice", lf.get("voice") == "en-US-AriaNeural")
os.environ["NYUN_LONGFORM_MIN_SECONDS"] = "600"
check("env threshold override", int(C.nyun_longform_conf().get("min_clip_seconds")) == 600)
del os.environ["NYUN_LONGFORM_MIN_SECONDS"]
check("env restored 480", int(C.nyun_longform_conf().get("min_clip_seconds")) == 480)

src = read("scripts/longform_compiler.py")
check("no hardcoded date in compiler", "2027-01-04" not in src and "2027-01" not in src and "1/4" not in src)

# ---------------------------------------------------------------- 2) 순수 함수
check("fmt_ts 0", LC.fmt_ts(0) == "00:00" and LC.fmt_ts(62) == "01:02" and LC.fmt_ts(3723) == "1:02:03")
check("chart_name english", LC.chart_name("muller_lyer") == "Müller-Lyer Illusion" and LC.chart_name("nope") == "Optical Illusion")
check("clip_set_hash order-insensitive",
      LC.clip_set_hash(["b", "a"]) == LC.clip_set_hash(["a", "b"]) and LC.clip_set_hash(["a"]) != LC.clip_set_hash(["b"]))

TYPES = ["afterimage", "motion_aftereffect", "cafe_wall", "hering", "muller_lyer", "ebbinghaus",
         "checker_shadow", "ponzo", "hermann_grid", "scintillating_grid", "zollner", "poggendorff",
         "kanizsa_triangle", "jastrow"]


def _cand(i, views=1200, dur=25.0, ct=None):
    return {"id": f"id{i:04d}", "channel": "nyunkkambbak", "format": "shorts", "title": f"clip {i}",
            "duration_sec": dur, "chart_type": ct if ct is not None else TYPES[i % 14],
            "file_path": f"c{i}.mp4", "upload_video_id": f"vid{i:04d}",
            "uploaded_at": f"2026-12-{10 + i % 20:02d}T00:00:00+00:00", "meta": {}, "views": views}


# 20편 × 25초 = 500초 → 480초 도달 (14종 1바퀴 + 6편 2바퀴째)
cands20 = [_cand(i, views=1100 + i * 10) for i in range(20)]
plan = LC.plan_volume(cands20, {}, set(), lf)
check("20x25s -> reached", plan["reached"] is True and plan["clip_sum_sec"] >= 480, str(plan["clip_sum_sec"]))
check("picked reaches threshold (20)", len(plan["picked"]) == 20, str(len(plan["picked"])))
check("sorted by views desc (first = highest)", plan["picked"][0]["views"] == max(c["views"] for c in cands20))
check("chart types all 14 covered", plan["chart_types"] == 14, str(plan["chart_types"]))
adj_same = any(str(a.get("chart_type")) == str(b.get("chart_type")) for a, b in zip(plan["picked"], plan["picked"][1:]))
check("no adjacent same chart type", adj_same is False)
check("clip_set_hash set", len(plan["clip_set_hash"]) == 40)
check("chart rounds 14 first + 6 second", plan.get("chart_rounds") == {"round1": 14, "round2": 6}, str(plan.get("chart_rounds")))
dup_cands = [_cand(i, views=1500) for i in range(14)]
dup_row = dict(_cand(0, views=4000))
dup_row["id"] = "dup0000"
dup_cands.append(dup_row)   # 같은 video_id(vid0000)·같은 chart_type → 2바퀴째에서 제외
pdup = LC.plan_volume(dup_cands, {}, set(), lf)
check("round2 skips same source video", pdup["chart_rounds"] == {"round1": 14, "round2": 0} and len(pdup["picked"]) == 14, str(pdup.get("chart_rounds")))
# v1.2: 같은 chart_type 최대 2편(3번째 제외) · 빈 chart_type 제외
cap3 = [_cand(0, views=5000, dur=200.0, ct="afterimage"), _cand(1, views=4000, dur=200.0, ct="afterimage"),
        _cand(2, views=3000, dur=200.0, ct="afterimage")]
pcap = LC.plan_volume(cap3, {}, set(), lf)
check("chart_type cap 2 per volume (v1.2)", len(pcap["picked"]) == 2 and pcap["excluded"]["chart_cap"] == 1
      and pcap["reached"] is False and pcap["chart_rounds"] == {"round1": 1, "round2": 1}, str(pcap["excluded"]))
noch = [dict(_cand(0, views=5000, dur=200.0, ct="")), _cand(1, views=4000, dur=200.0, ct="hering")]
pno = LC.plan_volume(noch, {}, set(), lf)
check("empty chart_type excluded (v1.2)", pno["eligible"] == 1 and pno["excluded"]["no_chart"] == 1 and len(pno["picked"]) == 1, str(pno["excluded"]))

# 14편 × 25초 = 350초 < 480 (14종 1바퀴 최대) → 미달
cands14 = [_cand(i, views=1500) for i in range(14)]
plan14 = LC.plan_volume(cands14, {}, set(), lf)
check("14 unique types = 350s -> not reached (why 2nd round allowed)", plan14["reached"] is False and plan14["clip_sum_sec"] == 350.0)
check("14 plan keeps all unique chart types", plan14["chart_types"] == 14)

# 필터: 조회수 1,000 미만 · 15초 미만 · 사용완료
mixed = [_cand(0, views=1500, dur=30.0),
         _cand(1, views=999, dur=30.0),
         _cand(2, views=2000, dur=10.0),
         _cand(3, views=2000, dur=30.0)]
pm = LC.plan_volume(mixed, {}, {"vid0003"}, lf)
check("filter low views", pm["excluded"]["low_views"] == 1)
check("filter short", pm["excluded"]["short"] == 1)
check("filter used", pm["excluded"]["used"] == 1)
check("filter leaves eligible 1", pm["eligible"] == 1 and len(pm["picked"]) == 1)
check("views map overrides row views", LC.plan_volume([_cand(0, views=0, dur=30.0)], {"vid0000": 2500}, set())["eligible"] == 1)

# ---------------------------------------------------------------- 3) 챕터
chapters = LC.build_chapters(plan["picked"], lf)
check("chapters start 00:00 Intro", chapters[0] == "00:00 Intro")
check("chapters end Outro", chapters[-1].endswith(" Outro"))
check("chapters count = clips+2", len(chapters) == 22, str(len(chapters)))
check("chapter_problems clean", LC.chapter_problems(chapters) == [], str(LC.chapter_problems(chapters)))
check("chapter has Illusion 1 — name", "Illusion 1 —" in chapters[1] and "Müller-Lyer" in " ".join(chapters))
bad = ["00:05 Intro", "00:10 A", "00:15 B"]
check("chapter_problems catches bad", len(LC.chapter_problems(bad)) >= 1)
short_ch = ["00:00 Intro", "00:12 A", "00:20 B", "00:30 Outro"]
check("chapter_problems catches <10s gap", any("10초 미만" in p for p in LC.chapter_problems(short_ch)))
# 카드 길이 연동
ch_long = LC.build_chapters(plan["picked"][:2], lf, intro_sec=13.0, card_lengths=[4.0, 4.5])
check("chapters use actual card lengths", ch_long[1].startswith("00:13 ") and ch_long[2].startswith("00:42 "), str(ch_long))

# ---------------------------------------------------------------- 4) 제목 · 설명 · 롱폼 업로드 분기
title = LC.build_title(1, 20, lf)
check("title has n + Vol.1", "20 Optical Illusions" in title and "Vol. 1" in title and len(title) <= 100, title)
desc = LC.build_description(title, plan["picked"], chapters, lf)
check("desc includes chapters", "00:00 Intro" in desc and chapters[1] in desc)
check("desc has no #shorts", "#shorts" not in desc)
check("desc includes AI notice", str(lf.get("ai_notice")) in desc)

lf_row = {"id": "33333333-3333-3333-3333-333333333333", "channel": "nyunkkambbak",
          "title": title, "format": "longform",
          "meta": {"longform": True, "clips": [{"video_id": p["upload_video_id"]} for p in plan["picked"]],
                   "chapters": chapters}}
check("is_longform_row True", U.is_longform_row(lf_row) is True)
check("is_longform_row meta fallback", U.is_longform_row({"channel": "nyunkkambbak", "format": "shorts", "meta": {"longform": True}}) is True)
check("is_longform_row other channel False (v1.2)",
      all(U.is_longform_row({"channel": ch, "format": "longform", "meta": {"longform": True}}) is False
          for ch in ("comma", "commafinds", "vector", "lighthouse", "gakkeum")))
pl = U.build_upload_payload(lf_row)
pdesc = str(pl["snippet"]["description"])
ptags = [str(t).lower() for t in (pl["snippet"].get("tags") or [])]
check("longform payload first line = nyun affiliate disclosure", pdesc.splitlines()[0] == C.nyun_description_disclosure())
check("longform payload chapters present", "00:00 Intro" in pdesc and chapters[1] in pdesc)
check("longform payload no #shorts", "#shorts" not in pdesc and "shorts" not in ptags)
check("longform payload validate english", U.validate_payload(pl, english=True) == [], str(U.validate_payload(pl, english=True)))
lpin = U.build_pinned_comment(lf_row)
check("longform pinned has chapters line", lpin.startswith("📌") and "Chapters in the description 👇" in lpin)
lptxt, lpmodel = U.build_pinned_for_upload(lf_row)
check("longform pinned bypasses LLM", lpmodel == "template" and lptxt == lpin)

# ---------------------------------------------------------------- 5) 컴파일러 소스(구조·안전)
check("compiler inserts pending longform row", "'pending'" in src and "'longform'" in src and "insert into public.mp4_reviews" in src)
check("compiler saves format column", "status, mark_overall, mark_summary, mark_result, mark_model, slot_key, run_date, source, format, meta)" in src)
check("compiler registers pending slot", "register_pending_slot(db, review_id, job, CHANNEL_CONFIG[CHANNEL])" in src)
check("compiler per-clip new TTS", "Illusion number {i}." in src and "synth_tts(text, voice, rate, tts)" in src
      and "edge_tts" in src and "clip_tts.append(tts)" in src)
check("compiler selfcheck gate before db", "if not check[\"ok\"]:" in src and src.find("render_selfcheck(out_mp4") < src.find("insert into public.mp4_reviews"))
check("compiler 1920x1080 bg blur center clip", "force_original_aspect_ratio=increase,crop={w}:{h},boxblur=24:2" in src and "overlay=x=(W-w)/2:y=0" in src)
check("compiler loudnorm LUFS", "loudnorm=I={lufs:.1f}:TP=-1.5:LRA=11" in src)
check("compiler thumbnail 1280x720", "w, h = 1280, 720" in src and "make_thumbnail(c, frames, n, total_dur)" in src)
check("rendered cards no emoji tofu", "👇" not in src and "MINUTE" in src)
check("compiler stores used_video_ids + clip_set_hash", '"used_video_ids": used_ids' in src and '"clip_set_hash": clip_set_hash(used_ids)' in src)
check("compiler dedupe: used excludes discarded-only", 'if str(row.get("status") or "") == "discarded":' in src)
check("compiler open longform guard", "status in ('pending','hold','approved')" in src and 'coalesce(upload_status,\'\') = \'\'' in src)
check("compiler maybe skips if same set hash", 'if plan["clip_set_hash"] in prev_clip_hashes(db):' in src)
check("compiler date from now (no hardcode)", "run_date = str(run_date or now.date().isoformat())[:10]" in src)

# ---------------------------------------------------------------- 6) 핸들러 · 퇴출 예외
check("HANDLERS compile registered", H.HANDLERS.get("compile") is H.handle_compile)
hs = read("worker/mw_routine_handlers.py")
check("handle_compile nyun only", 'if ch != "nyunkkambbak":' in hs and "눈깜빡 전용" in hs)
check("handle_compile dev-mode skip", "mw_mode.routines_paused()" in hs and "롱폼 컴필레이션 보류" in hs)
check("handle_compile calls maybe_compile", "longform_compiler.maybe_compile(db, views=views, now=now" in hs)
check("_nyun_views uses YouTube statistics", "def _nyun_views(db) -> dict:" in hs and '"part": "statistics"' in hs)
check("_nyun_views pagination (v1.2)", "nextPageToken" in hs and 'params["pageToken"] = token' in hs and "len(ids) >= 500" in hs)
check("ledger longform threshold 180s", "dur_sec > 180" in hs and 'is_long = dur_sec > 180' in hs)
check("ledger longform eviction D+14 (336h)", "if age_hours >= 336:" in hs and "D+14(336시간)" in hs)
check("ledger fresh recheck longform window", "336.0 if v.get(\"format\") == \"longform\" else 72.0" in hs)
check("ledger video_ledger format column", "evicted_at, reason, format) values (" in hs and "lit(v.get(\"format\") or \"shorts\")" in hs)
check("ledger reason d14_under300_longform", "d14_under300_longform" in hs)
check("shorts D+3 rule intact", "elif age_hours >= 72:" in hs and "verdict = \"evict\" if views < evict_min_views else \"survive\"" in hs)
check("ledger evict settings wired (GL-5)", 'get_setting(db, "ledger.evict_min_views", 300)' in hs
      and 'get_setting(db, "ledger.auto_private", True)' in hs)
check("ledger auto_private off guard (GL-5)", "elif not auto_private:" in hs and 'rec["error"] = "skip_auto_private_off"' in hs)

# ---------------------------------------------------------------- 7) SQL 슬롯
sqlp = ROOT / "sql" / "2026-12-25_1000_nyun_longform_daily.sql"
sql = sqlp.read_text(encoding="utf-8") if sqlp.exists() else ""
check("sql exists", sqlp.exists())
check("sql slot longform-nyun-daily", "'longform-nyun-daily'" in sql)
check("sql handler compile + channel", '"handler":"compile"' in sql and '"channel":"nyunkkambbak"' in sql)
check("sql daily 05:10-06:00", "310, 360" in sql and "'{1,2,3,4,5,6,7}'" in sql)
check("sql idempotent", "on conflict (slot_key) do nothing" in sql)

# ---------------------------------------------------------------- 8) maybe_compile 가짜 DB 경로
class FakeDB:
    def __init__(self, candidates):
        self.cands = candidates

    def q(self, sql, *a, **k):
        if "status in ('pending','hold','approved')" in sql:
            return [{"rows": []}]
        if "coalesce(format,'shorts') = 'longform') t" in sql:
            return [{"rows": []}]
        if "coalesce(meta->>'chart_type','') as chart_type" in sql:
            return [{"rows": json.dumps(self.cands)}]
        return [{"rows": []}]


r_below = LC.maybe_compile(FakeDB([{"id": "a", "channel": "nyunkkambbak", "format": "shorts", "title": "t",
                                   "duration_sec": 25.0, "chart_type": "afterimage", "file_path": "x.mp4",
                                   "upload_video_id": "v1", "upload_url": "", "uploaded_at": "", "meta": {}}]),
                           views={}, now=None)
check("maybe_compile below threshold -> skipped", r_below.get("status") == "skipped" and r_below.get("evidence", {}).get("reached") is False
      and "미달" in str(r_below.get("note")), str(r_below)[:120])

cands20_raw = [json.dumps({k: v for k, v in c.items() if k != "views"}) for c in cands20]
cands20_raw = [json.loads(x) for x in cands20_raw]
views20 = {c["upload_video_id"]: c["views"] for c in cands20}
orig_build = LC.build
built = {}


def _fake_build(db, picked, volume, **kw):
    built["volume"] = volume
    built["n"] = len(picked)
    return {"ok": True, "mp4_review_id": "44444444-4444-4444-4444-444444444444", "title": "T",
            "duration_sec": 560.0, "chapters": ["00:00 Intro", "x", "y", "Outro"], "selfcheck": {"ok": True},
            "note": "fake"}


LC.build = _fake_build
r_hit = LC.maybe_compile(FakeDB(cands20_raw), views=views20, now=None)
LC.build = orig_build
check("maybe_compile >=480 -> build called, done", r_hit.get("status") == "done" and built.get("n") == 20 and built.get("volume") == 1
      and r_hit.get("evidence", {}).get("mp4_review_id", "").startswith("4444"), str(r_hit)[:160])
check("maybe evidence has volume/duration/selfcheck", r_hit.get("evidence", {}).get("duration_sec") == 560.0
      and r_hit.get("evidence", {}).get("volume") == 1)

if fails:
    print("FAIL ·", len(fails), "/", len(CHECKED))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")
