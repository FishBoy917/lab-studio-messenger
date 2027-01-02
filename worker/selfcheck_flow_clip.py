# -*- coding: utf-8 -*-
"""selfcheck_flow_clip.py — 구글 플로우 '움직이는 영상' 서버 연결(flow-clip-v1) 자체 점검 (2027-01-02).

DB·네트워크 없음 — 가짜 DB(메모리 lab_settings) · 가짜 gate/resume · ffmpeg 실실행(클립 픽스처)만 쓴다.

점검 범위
  · FLOW_CLIP_ENABLED 기본 0(OFF) — poll/prepare DB·파일 접근 0 즉시 반환
  · 소재 압축: 긴 변 1080px(비율 유지) · q82 · 300KB 넘으면 q78 재인코딩 1회 · 원본 sha256 기록
  · 상태 전이: await_clip → clip_dropped → clips_ready / partial / fallback_zero → assembling → done · expired
  · 최종선 뒤 늦은 클립 무시(expired 후 파일 투입 → 상태 유지 · resume 0 · PG-4 0)
  · 중복 resume 멱등(assembling/done 재처리 0 · resume 1회) · 같은 해시 재처리 0
  · 동시 쓰기 보호(threading.Lock + 직전 재조회) — 병렬 등록에도 잡 유실 0
  · POST-PG4 매핑: pass→ai · fail→post_motion_fallback · unavailable/skipped→그 컷 0원 · 연속 3클립 → 조달 중단
  · pg4-v2 7종(⑦ product_detail) · pre-shop-v1(on_product 라벨만 통과 · QG_PRE_SHOP 기본 0)
  · 클립 씬 픽스처: 정지 컷+클립 컷 혼합 → mp4 길이·1080×1920·fps 24 · 실패 클립 → 그 컷 0원 모션 대체
  · 클립 씬 8.0초 초과 die · 클립이 장면보다 짧으면 die · 파일 없음 die · --fit 생략(에이전트·조립기 양쪽)
  · cron: 쇼핑 마감 −45/−30분 · 전단지 06:35/07:40 · 크레딧 일 STOP 176 · 월 STOP 9,500
  · 전단지 B1 배분(2건×3 + 6건×1 = 12클립 + 모션 12컷 · 60크레딧) · 자막·조립 스크립트
  · todo: comma_overlay 투명 오버레이 RGBA 1080×1920 · 기본 comma_frame 무변경
통과 → SELFCHECK OK n/n · exit 0, 실패 → FAIL · exit 1
"""
import argparse
import ast
import base64
import copy
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "scripts"))
os.chdir(HERE)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

from PIL import Image  # noqa: E402

import mw_flow_clip as FC  # noqa: E402
import mw_quality_gate as QG  # noqa: E402
import mw_flyer_gen as FG  # noqa: E402

fails, CHECKED = [], []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="flowclip_selfcheck_"))
FFMPEG = shutil.which("ffmpeg") or ""
FFPROBE = shutil.which("ffprobe") or ""


# ================================================================ 가짜 DB (lab_settings 메모리)
class FakeDB:
    """mw_flow_clip 이 쓰는 SQL 두 가지(select value / upsert) 만 흉내내는 메모리 DB."""

    def __init__(self):
        self.settings = {}
        self.calls = 0
        self.writes = 0
        self._db_lock = threading.Lock()
        self.delay_s = 0.0

    def q(self, sql: str):
        self.calls += 1
        s = str(sql or "")
        if self.delay_s:
            time.sleep(self.delay_s)
        with self._db_lock:
            if s.strip().lower().startswith("select value from public.lab_settings"):
                if "'flow.queue'" in s:
                    v = self.settings.get("flow.queue")
                    return [{"value": copy.deepcopy(v)}] if v is not None else []
                return []
            if "insert into public.lab_settings" in s and "on conflict (key) do update" in s:
                m = re.search(r"values\s*\('flow\.queue',\s*'(.*)'::jsonb,\s*now\(\)", s, re.S)
                if not m:
                    raise AssertionError("FakeDB: upsert parse failed: " + s[:120])
                raw = m.group(1).replace("''", "'")
                self.settings["flow.queue"] = json.loads(raw)
                self.writes += 1
                return []
            raise AssertionError("FakeDB: unexpected sql: " + s[:120])


def make_src_image(path: Path, size=(2400, 1600), noise=False):
    w, h = size
    if noise:
        # 고엔트로피 노이즈 → JPG q82 로 300KB 초과(q78 재인코딩 유도)
        import random
        rnd = random.Random(7)
        buf = bytes(rnd.getrandbits(8) for _ in range(w * h * 3))
        im = Image.frombytes("RGB", (w, h), buf)
    else:
        im = Image.new("RGB", (w, h), (30, 110, 180))
        for y in range(0, h, 24):
            for x in range(0, w, 24):
                im.putpixel((x, min(h - 1, y)), ((x * 7) % 255, (y * 5) % 255, 90))
    im.save(path, "JPEG", quality=95)
    return path


def make_clip(path: Path, seconds=8.0, w=720, h=1280, color=None):
    if color:
        vf = f"color=c={color}:s={w}x{h}:r=24:d={seconds}"
        cmd = [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", vf, "-c:v", "libx264", "-preset", "ultrafast",
               "-pix_fmt", "yuv420p", "-r", "24", str(path)]
    else:
        cmd = [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={w}x{h}:rate=24:duration={seconds}",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-r", "24", str(path)]
    subprocess.run(cmd, check=True)
    return path


def set_mtime(path: Path, epoch: float):
    os.utime(str(path), (epoch, epoch))


def iso(dt):
    return FC._iso(dt)


# ================================================================ ① OFF 기본
os.environ.pop("FLOW_CLIP_ENABLED", None)
check("O1 FLOW_CLIP_ENABLED 기본 0 → enabled() False", FC.enabled() is False)
db_off = FakeDB()
r = FC.poll(db_off, notify_fn=lambda t: None, resume_fn=lambda *a: None)
check("O2 OFF poll → skipped·calls 0·DB 호출 0", r.get("skipped") is True and r.get("calls") == 0 and db_off.calls == 0, str(r))
r = FC.prepare(db_off, kind="shopping", channel="comma", target={"video_id": "v1"},
               sources=[{"clip": 1, "scene_idx": 0, "orig": "x"}])
check("O3 OFF prepare → skipped·DB/파일 0", r.get("skipped") is True and r.get("ok") is False and db_off.calls == 0, str(r))
check("O4 OFF root_dir 접근 없음(파일 0)", not (TMP / "off_should_not_exist").exists())
os.environ["FLOW_CLIP_ENABLED"] = "1"
check("O5 FLOW_CLIP_ENABLED=1 → enabled() True", FC.enabled() is True)
os.environ.pop("FLOW_CLIP_ENABLED", None)
check("O6 policy.enabled=True 강제 가능", FC.enabled({"enabled": True}) is True and FC.enabled({"enabled": "0"}) is False)

# ================================================================ ② 소재 압축
src_big = make_src_image(TMP / "src_plain.jpg", (2400, 1600))
comp = FC.compress_source(src_big, TMP / "out" / "clip1_1080.jpg")
with Image.open(comp["path"]) as im:
    cw, ch = im.size
check("C1 긴 변 1080px (2400×1600 → 1080×720)", max(cw, ch) == 1080 and (cw, ch) == (1080, 720), f"{cw}x{ch}")
check("C2 비율 유지(크롭·패드 0) · q82", abs(cw / ch - 1.5) < 0.01 and comp["q"] == 82 and comp["retried_q"] is False, str(comp))
check("C3 원본 별도 보관 + sha256 기록", comp["orig_sha256"] == FC._file_sha256(src_big) and comp["sha256"] == FC._file_sha256(Path(comp["path"])))
check("C4 300KB 이하 평면 이미지", comp["bytes"] <= 300 * 1024 and comp["over_limit"] is False, str(comp["bytes"]))
src_noise = make_src_image(TMP / "src_noise.jpg", (2400, 1600), noise=True)
comp2 = FC.compress_source(src_noise, TMP / "out" / "clip2_1080.jpg")
check("C5 300KB 초과 → q78 재인코딩 1회", comp2["q"] in (78, 82) and comp2["retried_q"] is True and comp2["q"] == 78, str(comp2))
check("C6 q78 재인코딩 후에도 긴 변 1080·해상도 유지", max(comp2["w"], comp2["h"]) == 1080 and comp2["w"] == 1080, str(comp2))
check("C7 q78 크기 < q82 크기(재인코딩 1회로 감소)", comp2["bytes"] < FC.compress_source(src_noise, TMP / "out" / "cmp82.jpg", retry_quality=82)["bytes"])

# ================================================================ ③ 상태 전이 · PG-4 매핑
ROOT = TMP / "flow_clips"
pol = {"enabled": True, "root": str(ROOT)}
NOW = FC._as_kst("2027-01-04T08:00:00+09:00")


def new_db_with_job(job_id="vid1-shopping", kind="shopping", clips=2, deadline_final="2027-01-04T09:00:00+09:00",
                    scene_idxs=None, carries=True, now=NOW):
    db = FakeDB()
    scene_idxs = scene_idxs or list(range(clips))
    sources = []
    for n in range(1, clips + 1):
        s = make_src_image(TMP / f"src_{job_id}_{n}.jpg", (1600, 1200))
        sources.append({"clip": n, "scene_idx": scene_idxs[n - 1], "orig": str(s)})
    prep = FC.prepare(db, kind=kind, channel=("comma" if kind == "shopping" else "flyer"),
                      target={"video_id": job_id.split("-")[0], "scene_idxs": scene_idxs},
                      sources=sources, snapshot={"video_id": job_id.split("-")[0], "script": {"title": "t"}, "job": {}},
                      deadline_generate=iso(NOW), deadline_final=deadline_final, now=now, policy=pol)
    assert prep["ok"], prep
    return db, prep["job"]


resume_calls = []


def resume_stub(db, job, clips):
    resume_calls.append({"job_id": job.get("job_id"), "status": job.get("status"), "clips": clips})
    ok = any(c.get("gen_type") == "ai" for c in clips)
    return {"ok": ok, "status": "done" if ok else "fallback_zero", "review_id": "rv-" + str(job.get("job_id")),
            "reason": "" if ok else "zero_ai_clips"}


# pass gate stub
gate_pass = lambda clip, ref, check_set="pg4-v1": {"verdict": "pass", "action": "ready", "gen_type": "ai", "check_set": check_set,
                                                    "prompt_version": "pg4-v2" if check_set == "pg4-v2" else "pg4-v1",
                                                    "checks": {}, "fail_count": 0, "reason": "all_pass"}
gate_fail = lambda clip, ref, check_set="pg4-v1": {"verdict": "fail", "action": "replace_clip_motion", "check_set": check_set,
                                                    "prompt_version": "pg4-v2", "checks": {"product_detail": {"pass": False}},
                                                    "fail_count": 1, "reason": "violation: product_detail"}
gate_unavail = lambda clip, ref, check_set="pg4-v1": {"verdict": "unavailable", "action": "hold", "check_set": check_set,
                                                      "reason": "unavailable: HTTP 429"}

# A) 2클립 모두 pass → clips_ready → assembling → done (full)
resume_calls.clear()
db, job = new_db_with_job("vidA-shopping", clips=2)
jid = job["job_id"]
make_clip(ROOT / jid / "clip_1.mp4", 8.0)
make_clip(ROOT / jid / "clip_2.mp4", 8.0)
out = FC.poll(db, now=NOW + FC.timedelta(seconds=60), policy=pol, gate_fn=gate_pass, resume_fn=resume_stub, notify_fn=lambda t: None)
check("S1 drop 2개 감지 → dropped 2", out["dropped"] == 2 and out["passed"] == 2, str(out))
q = FC.load_queue(db)
jA = FC._find(q["jobs"], jid)
evs = [e["to"] for e in jA["events"]]
check("S2 상태 전이 await_clip→clip_dropped→clips_ready→assembling→done",
      evs == ["await_clip", "clip_dropped", "clips_ready", "assembling", "done"], str(evs))
check("S3 판정 full · 버킷 full_video", jA["decision"]["decision"] == "full" and jA["decision"]["bucket"] == "full_video")
check("S4 resume 1회 호출 · clips 2개 ai · scene_idx 0,1", len(resume_calls) == 1 and [c["gen_type"] for c in resume_calls[0]["clips"]] == ["ai", "ai"]
      and [c["scene_idx"] for c in resume_calls[0]["clips"]] == [0, 1], str(resume_calls))
check("S5 pg4 기록에 check_set pg4-v2(쇼핑)", all(g["check_set"] == "pg4-v2" for g in jA["pg4"]) and jA["pg4"][0]["prompt_version"] == "pg4-v2")
check("S6 크레딧 계상 used=10(2클립×5)", jA["credits"]["used"] == 10 and jA["credits"]["planned"] == 10, str(jA["credits"]))
out2 = FC.poll(db, now=NOW + FC.timedelta(seconds=120), policy=pol, gate_fn=gate_pass, resume_fn=resume_stub, notify_fn=lambda t: None)
check("S7 중복 poll 멱등 — resume 재호출 0 · done 재처리 0", len(resume_calls) == 1 and out2["checked"] == 0, str(out2))

# B) 1 pass + 1 fail → partial → done
resume_calls.clear()
db, job = new_db_with_job("vidB-shopping", clips=2)
jid = job["job_id"]
make_clip(ROOT / jid / "clip_1.mp4", 8.0)
make_clip(ROOT / jid / "clip_2.mp4", 8.0)


def gate_mixed(clip, ref, check_set="pg4-v1"):
    return gate_pass(clip, ref, check_set) if clip.endswith("clip_1.mp4") else gate_fail(clip, ref, check_set)


out = FC.poll(db, now=NOW + FC.timedelta(seconds=60), policy=pol, gate_fn=gate_mixed, resume_fn=resume_stub, notify_fn=lambda t: None)
jB = FC._find(FC.load_queue(db)["jobs"], jid)
evs = [e["to"] for e in jB["events"]]
check("S8 1 pass 1 fail → partial_replace → partial → assembling → done",
      evs == ["await_clip", "clip_dropped", "partial", "assembling", "done"] and jB["decision"]["decision"] == "partial_replace", str(evs))
check("S9 fail 컷은 post_motion_fallback · pass 컷만 ai", [c["gen_type"] for c in resume_calls[0]["clips"]] == ["ai", "post_motion_fallback"])
check("S10 partial = 풀영상 아님(부분 대체) · 실적 버킷 partial_replace", jB["decision"]["bucket"] == "partial_replace")

# C) 모두 fail → fallback_zero → done(ok False → fallback_zero)
resume_calls.clear()
db, job = new_db_with_job("vidC-shopping", clips=2)
jid = job["job_id"]
make_clip(ROOT / jid / "clip_1.mp4", 8.0)
make_clip(ROOT / jid / "clip_2.mp4", 8.0)
out = FC.poll(db, now=NOW + FC.timedelta(seconds=60), policy=pol, gate_fn=gate_fail, resume_fn=resume_stub, notify_fn=lambda t: None)
jC = FC._find(FC.load_queue(db)["jobs"], jid)
evs = [e["to"] for e in jC["events"]]
check("S11 모두 fail → fallback_zero → assembling → 최종 fallback_zero",
      evs == ["await_clip", "clip_dropped", "fallback_zero", "assembling", "fallback_zero"], str(evs))
check("S12 0원 대체 시 resume 이 clips 0개 ai 로 불림(0원 모션 렌더)", all(c["gen_type"] == "post_motion_fallback" for c in resume_calls[0]["clips"]))

# D) unavailable(gate off/skipped 포함) → 그 컷 0원 통일 매핑 · note pg4_unavailable
resume_calls.clear()
db, job = new_db_with_job("vidD-shopping", clips=2)
jid = job["job_id"]
make_clip(ROOT / jid / "clip_1.mp4", 8.0)
make_clip(ROOT / jid / "clip_2.mp4", 8.0)


def gate_off_skip(clip, ref, check_set="pg4-v1"):
    return {"verdict": "skipped", "action": "ready", "skipped": True, "reason": "gate_off"}


out = FC.poll(db, now=NOW + FC.timedelta(seconds=60), policy=pol, gate_fn=gate_off_skip, resume_fn=resume_stub, notify_fn=lambda t: None)
jD = FC._find(FC.load_queue(db)["jobs"], jid)
check("S13 gate_off(skipped) → AI 클립으로 쓰지 않음(fail-closed 0원)", jD["pg4"][0]["verdict"] == "unavailable"
      and jD["pg4"][0]["gen_type"] == "post_motion_fallback" and jD["pg4"][0]["note"] == "pg4_unavailable", str(jD["pg4"][0]))
check("S14 unavailable 만 있는 잡 → fallback_zero(0원)", jD["status"] == "fallback_zero" and jD["decision"]["decision"] == "zero_motion")

# E) unavailable 연속 3클립 → 그날 조달 중단(queue.stop) + 알림 1회
dbE = FakeDB()
prepE = FC.prepare(dbE, kind="shopping", channel="comma", target={"video_id": "vidE", "scene_idxs": [0, 1, 2]},
                   sources=[{"clip": n, "scene_idx": n - 1, "orig": str(make_src_image(TMP / f"srcE{n}.jpg", (1200, 900)))}
                            for n in (1, 2, 3)],
                   snapshot={"video_id": "vidE"}, deadline_generate=iso(NOW),
                   deadline_final="2027-01-04T09:00:00+09:00", now=NOW, policy=pol)
jidE = prepE["job_id"]
for n in (1, 2, 3):
    make_clip(ROOT / jidE / f"clip_{n}.mp4", 8.0)
notes = []
outE = FC.poll(dbE, now=NOW + FC.timedelta(seconds=30), policy=pol, gate_fn=gate_unavail, resume_fn=resume_stub,
               notify_fn=notes.append)
qE = FC.load_queue(dbE)
check("S15 unavailable 연속 3클립 → queue.stop 기록", (qE.get("stop") or {}).get("reason") == "pg4_unavailable_streak", str(qE.get("stop")))
check("S16 조달 중단 알림 1회 발송", any("연속 3클립" in str(t) for t in notes) and len(notes) == 1, str(notes))
prepE2 = FC.prepare(dbE, kind="shopping", channel="comma", target={"video_id": "vidE2"},
                    sources=[{"clip": 1, "scene_idx": 0, "orig": str(make_src_image(TMP / "srcE9.jpg", (1200, 900)))}],
                    snapshot={"video_id": "vidE2"}, deadline_generate=iso(NOW),
                    deadline_final="2027-01-04T09:00:00+09:00", now=NOW, policy=pol)
check("S17 조달 중단 뒤 새 잡 등록 거부(day_stop)", prepE2.get("ok") is False and "day_stop" in str(prepE2.get("reason")), str(prepE2.get("reason")))

# ================================================================ ④ expired · 늦은 클립 무시
resume_calls.clear()
db, job = new_db_with_job("vidF-shopping", clips=2, deadline_final="2027-01-04T09:00:00+09:00")
jid = job["job_id"]
after = FC._as_kst("2027-01-04T09:05:00+09:00")
out = FC.poll(db, now=after, policy=pol, gate_fn=gate_pass, resume_fn=resume_stub, notify_fn=lambda t: None)
jF = FC._find(FC.load_queue(db)["jobs"], jid)
check("E1 최종선 초과 미도착 → expired + 알림", jF["status"] == "expired" and jid in out["expired"] and any("최종선" in str(t) for t in out["notified"]), str(jF["status"]))
# 최종선 뒤 늦게 도착한 클립 — mtime 은 now(최종선 후) · expired 라 무시
make_clip(ROOT / jid / "clip_1.mp4", 8.0)
set_mtime(ROOT / jid / "clip_1.mp4", (after + FC.timedelta(seconds=10)).timestamp())
out = FC.poll(db, now=after + FC.timedelta(seconds=60), policy=pol, gate_fn=gate_pass, resume_fn=resume_stub, notify_fn=lambda t: None)
jF2 = FC._find(FC.load_queue(db)["jobs"], jid)
check("E2 expired 후 늦은 클립 파일 → 읽지 않음(drops 0 · pg4 0 · resume 0)",
      jF2["status"] == "expired" and not jF2["drops"] and not jF2["pg4"] and len(resume_calls) == 0, str(jF2["drops"]))
# 최종선 직전에 떨어졌지만 poll 이 늦게 돈 경우 → mtime 이 최종선 이전이면 인정(유실 0)
db, job = new_db_with_job("vidG-shopping", clips=1, deadline_final="2027-01-04T09:00:00+09:00")
jid = job["job_id"]
make_clip(ROOT / jid / "clip_1.mp4", 8.0)
set_mtime(ROOT / jid / "clip_1.mp4", (after - FC.timedelta(minutes=10)).timestamp())
out = FC.poll(db, now=after, policy=pol, gate_fn=gate_pass, resume_fn=resume_stub, notify_fn=lambda t: None)
jG = FC._find(FC.load_queue(db)["jobs"], jid)
check("E3 최종선 전 mtime 클립은 poll 이 늦어도 처리(clips_ready→done)", jG["status"] == "done" and jG["decision"]["decision"] == "full", str(jG["status"]))
# 일부만 도착 + 최종선 초과 → 도착분 통과면 partial 로 진행, 미도착 컷은 0원
resume_calls.clear()
db, job = new_db_with_job("vidH-shopping", clips=2, deadline_final="2027-01-04T09:00:00+09:00")
jid = job["job_id"]
make_clip(ROOT / jid / "clip_1.mp4", 8.0)
set_mtime(ROOT / jid / "clip_1.mp4", (after - FC.timedelta(minutes=10)).timestamp())
out = FC.poll(db, now=after, policy=pol, gate_fn=gate_pass, resume_fn=resume_stub, notify_fn=lambda t: None)
jH = FC._find(FC.load_queue(db)["jobs"], jid)
check("E4 일부 도착+최종선 초과 → partial · 미도착 컷 0원 모션", jH["decision"]["decision"] == "partial_replace"
      and [c["gen_type"] for c in resume_calls[0]["clips"]] == ["ai", "post_motion_fallback"], str(jH.get("decision")))

# ================================================================ ⑤ 같은 해시 재처리 0 · idempotent prepare
resume_calls.clear()
db, job = new_db_with_job("vidI-shopping", clips=1)
jid = job["job_id"]
make_clip(ROOT / jid / "clip_1.mp4", 4.0)
out = FC.poll(db, now=NOW + FC.timedelta(seconds=10), policy=pol, gate_fn=gate_pass, resume_fn=resume_stub, notify_fn=lambda t: None)
jI = FC._find(FC.load_queue(db)["jobs"], jid)
# drop 기록 후 expire 될 상황을 만들지 않고, 같은 해시 drop 이 이미 있으면 다시 안 읽는지 _scan_drops 직접 확인
drops_before = len(jI["drops"])
again = FC._scan_drops(jI, ROOT, FC._parse_dt(jI.get("deadline_final")))
check("I1 같은 해시 drop 재감지 0(sha256 멱등)", drops_before == 1 and again == [], str(again))
db2 = FakeDB()
orig = make_src_image(TMP / "src_idem.jpg", (1600, 1200))
p1 = FC.prepare(db2, kind="shopping", channel="comma", target={"video_id": "vidJ"}, sources=[{"clip": 1, "scene_idx": 0, "orig": str(orig)}],
                snapshot={"video_id": "vidJ"}, deadline_generate=iso(NOW), deadline_final=iso(NOW + FC.timedelta(hours=1)), now=NOW, policy=pol)
p2 = FC.prepare(db2, kind="shopping", channel="comma", target={"video_id": "vidJ"}, sources=[{"clip": 1, "scene_idx": 0, "orig": str(orig)}],
                snapshot={"video_id": "vidJ"}, deadline_generate=iso(NOW), deadline_final=iso(NOW + FC.timedelta(hours=1)), now=NOW, policy=pol)
q2 = FC.load_queue(db2)
check("I2 같은 job_id prepare 2회 → 잡 1개 · existing True", p1["ok"] and p2["existing"] is True and len(q2["jobs"]) == 1, str(len(q2["jobs"])))
check("I3 job_id = <video_id>-<kind>", p1["job_id"] == "vidJ-shopping")
# done 잡 prepare 재호출 → 재등록 0(멱등)
q2["jobs"][0]["status"] = "done"
db2.settings["flow.queue"] = q2
p3 = FC.prepare(db2, kind="shopping", channel="comma", target={"video_id": "vidJ"}, sources=[{"clip": 1, "scene_idx": 0, "orig": str(orig)}],
                snapshot={"video_id": "vidJ"}, now=NOW, policy=pol)
check("I4 done 잡 prepare 재호출 → 갱신 0 · existing", p3["existing"] is True and FC.load_queue(db2)["jobs"][0]["status"] == "done")
# 재생성(다른 sha) — 최신 drop 기준 재판정
resume_calls.clear()
db, job = new_db_with_job("vidRg-shopping", clips=2)
jid = job["job_id"]
make_clip(ROOT / jid / "clip_1.mp4", 8.0)
out = FC.poll(db, now=NOW + FC.timedelta(seconds=10), policy=pol, gate_fn=gate_fail, resume_fn=resume_stub, notify_fn=lambda t: None)
jRg = FC._find(FC.load_queue(db)["jobs"], jid)
check("I5 2클립 중 1컷만 도착(fail) → 판정 보류(clip_dropped)", jRg["status"] == "clip_dropped" and jRg.get("decision") is None, str(jRg.get("status")))
make_clip(ROOT / jid / "clip_1.mp4", 6.0)      # 재생성 — 다른 내용·다른 sha256
out = FC.poll(db, now=NOW + FC.timedelta(seconds=15), policy=pol, gate_fn=gate_pass, resume_fn=resume_stub, notify_fn=lambda t: None)
make_clip(ROOT / jid / "clip_2.mp4", 8.0)
out = FC.poll(db, now=NOW + FC.timedelta(seconds=20), policy=pol, gate_fn=gate_pass, resume_fn=resume_stub, notify_fn=lambda t: None)
jRg2 = FC._find(FC.load_queue(db)["jobs"], jid)
check("I6 재생성 클립(다른 sha) → 최신 drop 기준 재판정 → full · done",
      jRg2["status"] == "done" and jRg2["decision"]["decision"] == "full" and len(jRg2["drops"]) == 3
      and [c["gen_type"] for c in resume_calls[-1]["clips"]] == ["ai", "ai"], str(jRg2.get("decision")))

# ================================================================ ⑥ 동시 쓰기 보호
dbC = FakeDB()
dbC.delay_s = 0.002
errors = []


def worker(t):
    try:
        for k in range(5):
            src = make_src_image(TMP / f"src_thr_{t}_{k}.jpg", (1080, 720))
            FC.update_queue(dbC, lambda q: q["jobs"].append({"job_id": f"t{t}-{k}", "status": "await_clip"}), policy=pol)
    except Exception as error:  # noqa: BLE001
        errors.append(str(error))


threads = [threading.Thread(target=worker, args=(t,)) for t in range(4)]
for th in threads:
    th.start()
for th in threads:
    th.join()
qC = FC.load_queue(dbC)
check("W1 동시 4스레드×5건 등록 → 20잡 전부 보존(유실 0)", not errors and len(qC["jobs"]) == 20, f"{len(qC['jobs'])} errors={errors[:1]}")

# ================================================================ ⑦ 크레딧 캡 · 마감 시각
dead = FC.shopping_deadlines("comma", now=FC._as_kst("2027-01-04T01:00:00+09:00"))
check("T1 쇼핑 마감 = 공개 −45분 생성 착수 / −30분 최종선 (09:30 → 08:45 / 09:00)",
      dead["deadline_generate"].endswith("08:45:00+09:00") and dead["deadline_final"].endswith("09:00:00+09:00")
      and dead["publish_at"].endswith("09:30:00+09:00"), str(dead))
dead2 = FC.shopping_deadlines("commafinds", now=FC._as_kst("2027-01-04T01:00:00+09:00"))
check("T2 commafinds 마감 = 11:30 공개 → 10:45 / 11:00", dead2["publish_at"].endswith("11:30:00+09:00") and dead2["deadline_generate"].endswith("10:45:00+09:00"))
fdl = FC.flyer_deadlines(FC._as_kst("2027-01-06T06:00:00+09:00"))
check("T3 전단지 마감 = 06:35 생성 착수 / 07:40 최종선 / 07:45 게시", fdl["deadline_generate"].endswith("06:35:00+09:00")
      and fdl["deadline_final"].endswith("07:40:00+09:00") and fdl["publish_at"].endswith("07:45:00+09:00"), str(fdl))
# 일 STOP 176: 170 사용 상태에서 10 크레딧 등록 거부
qcap = {"jobs": [{"job_id": "x1", "status": "done", "created_at": iso(NOW), "credits": {"planned": 170, "used": 170}}]}
cs = FC.credits_summary(qcap, now=NOW)
check("T4 일 170 크레딧 사용 → WARN 148·STOP 176 미달(170<176)", cs["day_warn_hit"] is True and cs["day_stop_hit"] is False, str(cs["day_total"]))
cap = FC.can_plan(qcap, 10, now=NOW)
check("T5 170 + 10 = 180 > STOP 176 → 등록 거부", cap["ok"] is False and cap["reason"] == "day_credit_stop", str(cap["reason"]))
cap2 = FC.can_plan(qcap, 5, now=NOW)
check("T6 170 + 5 = 175 ≤ 176 → 허용", cap2["ok"] is True)
qmon = {"jobs": [{"job_id": "m1", "status": "done", "created_at": "2027-01-01T10:00:00+09:00", "credits": {"planned": 9450, "used": 9450}}]}
cap3 = FC.can_plan(qmon, 100, now=NOW)
check("T7 월 9,450 + 100 > 월 STOP 9,500 → 등록 거부", cap3["ok"] is False and cap3["reason"] == "month_credit_stop", str(cap3["reason"]))
qstop = {"jobs": [], "stop": {"date": "2027-01-04", "reason": "pg4_unavailable_streak"}}
check("T8 그날 조달 중단(stop) → can_plan 거부", FC.can_plan(qstop, 5, now=NOW)["reason"].startswith("day_stop"))
# 정리: terminal 24h 뒤 제거 · 최근 50잡
qpr = {"jobs": [{"job_id": "old", "status": "done", "updated_at": iso(NOW - FC.timedelta(hours=25))},
                {"job_id": "new", "status": "done", "updated_at": iso(NOW - FC.timedelta(hours=1))},
                {"job_id": "act", "status": "await_clip", "updated_at": iso(NOW - FC.timedelta(hours=30))}]}
FC._prune(qpr, NOW)
check("T9 terminal 24h 뒤 제거 · 활성 잡은 나이 무관 보존", [j["job_id"] for j in qpr["jobs"]] == ["new", "act"], str([j["job_id"] for j in qpr["jobs"]]))
# manifest 크레딧 읽기
jdir = ROOT / "manifest-test"
jdir.mkdir(parents=True, exist_ok=True)
(jdir / "manifest.json").write_text(json.dumps({"schema": "c4-flyer-clip-manifest-v1",
    "generation": {"model": "Veo 3.1 Lite", "credits_per_clip": 5, "credits_planned": 15, "credits_used_total": 20,
                   "credit_balance_before": 10050, "credit_balance_after": 10030}, "clips": [{"clip": 1, "output": "clip_1.mp4"}]}), encoding="utf-8")
mf = FC._read_manifest(jdir)
check("T10 manifest.json(파일럿 스키마) 크레딧 읽기", mf["credits_used_total"] == 20 and mf["credit_balance_after"] == 10030 and mf["model"] == "Veo 3.1 Lite", str(mf))

# ================================================================ ⑧ POST-PG4 pg4-v2 · PRE pre-shop-v1 (실코드 + 스텁 transport)
def env(text, tokens=(120, 40)):
    return {"candidates": [{"content": {"parts": [{"text": text}]}}],
            "usageMetadata": {"promptTokenCount": tokens[0], "candidatesTokenCount": tokens[1]}}


class Stub:
    def __init__(self, responses):
        self.responses = list(responses) if isinstance(responses, list) else [responses]
        self.calls = []

    def __call__(self, url, payload, headers, timeout):
        self.calls.append({"url": url, "payload": payload, "headers": headers, "timeout": timeout})
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        if callable(item):
            return item(payload)
        return env(str(item))

    def prompt(self, i=0):
        parts = self.calls[i]["payload"]["contents"][0]["parts"]
        return "".join(p.get("text", "") for p in parts if "text" in p)


def qg_pol(transport, **kw):
    p = {"enabled": True, "transport": transport, "retry_delays": (0, 0), "sleep": lambda s: None}
    p.update(kw)
    return p


GOLD_POST7_PASS = json.dumps({"checks": {k: {"pass": True, "evidence": "이상 없음"} for k in
                                         QG.POST_CHECK_KEYS_V2}, "overall": "pass", "fail_count": 0, "notes": ""}, ensure_ascii=False)
GOLD_POST7_FAIL_DETAIL = json.dumps({"checks": {**{k: {"pass": True, "evidence": ""} for k in QG.POST_CHECK_KEYS},
                                               "product_detail": {"pass": False, "evidence": "지퍼 위치가 달라짐"}},
                                     "overall": "fail", "fail_count": 1, "notes": ""}, ensure_ascii=False)
GOLD_POST6_PASS = json.dumps({"checks": {k: {"pass": True, "evidence": ""} for k in QG.POST_CHECK_KEYS},
                              "overall": "pass", "fail_count": 0, "notes": ""}, ensure_ascii=False)

ref_img = make_src_image(TMP / "ref_916.jpg", (1080, 1920))
clip_pg = make_clip(TMP / "clip_pg.mp4", 8.0)

# v2 pass(7종)
st = Stub(GOLD_POST7_PASS)
r = QG.post_pg4_gate(clip_pg, ref_img, policy=qg_pol(st), check_set="pg4-v2")
check("G1 pg4-v2 → prompt_version pg4-v2 · 7종 · verdict pass/ready/ai",
      r["verdict"] == "pass" and r["action"] == "ready" and r["prompt_version"] == "pg4-v2" and r["check_set"] == "pg4-v2"
      and len(r["check_keys"]) == 7 and "product_detail" in r["checks"], str(r.get("reason")))
check("G2 pg4-v2 프롬프트에 ⑦ product_detail 포함 · 5장 1회 호출", "product_detail" in st.prompt(0) and len(st.calls) == 1
      and st.prompt(0).count("product_detail") >= 1)
check("G3 pg4-v2 pass reason all_7_checks_pass · tokens 기록", r["reason"] == "all_7_checks_pass" and r["tokens"]["in"] == 120 and r["tokens"]["out"] == 40, str(r.get("reason")))
# v2 fail(product_detail) → fail/replace_clip_motion/post_motion_fallback
st = Stub(GOLD_POST7_FAIL_DETAIL)
r = QG.post_pg4_gate(clip_pg, ref_img, policy=qg_pol(st), check_set="pg4-v2")
check("G4 pg4-v2 ⑦ 위반 1건 → fail · replace_clip_motion · post_motion_fallback",
      r["verdict"] == "fail" and r["action"] == "replace_clip_motion" and r["gen_type"] == "post_motion_fallback"
      and r["fail_count"] == 1 and "product_detail" in r["reason"], str(r.get("reason")))
# v2 응답에 product_detail 키 없음 → 스키마 위반 → unavailable/hold
st = Stub(GOLD_POST6_PASS)
r = QG.post_pg4_gate(clip_pg, ref_img, policy=qg_pol(st), check_set="pg4-v2")
check("G5 pg4-v2 인데 6종 응답 → 스키마 위반 → unavailable·hold", r["verdict"] == "unavailable" and r["action"] == "hold", str(r["verdict"]))
# v1 기본은 그대로 6종
st = Stub(GOLD_POST6_PASS)
r = QG.post_pg4_gate(clip_pg, ref_img, policy=qg_pol(st))
check("G6 기본 check_set=pg4-v1 · 6종 · all_6_checks_pass(기존 동일)", r["verdict"] == "pass" and r["prompt_version"] == "pg4-v1"
      and r["reason"] == "all_6_checks_pass" and len(r["check_keys"]) == 6, str(r.get("prompt_version")))
check("G7 shop_check_set: 쇼핑 2채널만 pg4-v2", QG.shop_check_set("comma") == "pg4-v2" and QG.shop_check_set("commafinds") == "pg4-v2"
      and QG.shop_check_set("flyer") == "pg4-v1")

# PRE pre-shop-v1
GOLD_PRE_SHOP_LABEL = json.dumps({"has_text": True, "text_items": [{"str": "100% 면", "readable": True, "kind": "product_label",
                                   "on_product": True, "bbox": [100, 200, 400, 260]}], "person_closeup": False, "notes": ""}, ensure_ascii=False)
GOLD_PRE_SHOP_SIGN = json.dumps({"has_text": True, "text_items": [{"str": "SALE", "readable": True, "kind": "sign",
                                  "on_product": False, "bbox": [50, 50, 400, 150]}], "person_closeup": False, "notes": ""}, ensure_ascii=False)
GOLD_PRE_SHOP_NONE = json.dumps({"has_text": False, "text_items": [], "person_closeup": False, "notes": ""}, ensure_ascii=False)
GOLD_PRE_SHOP_PERSON = json.dumps({"has_text": False, "text_items": [], "person_closeup": True, "notes": ""}, ensure_ascii=False)
GOLD_PRE_SHOP_MISSING = json.dumps({"has_text": True, "text_items": [{"str": "면 100%", "readable": True, "kind": "product_label",
                                     "bbox": [1, 2, 3, 4]}], "person_closeup": False}, ensure_ascii=False)
prod_img = make_src_image(TMP / "prod.jpg", (1200, 1200))

st = Stub(GOLD_PRE_SHOP_LABEL)
r = QG.pre_img_gate(prod_img, channel="comma", policy=qg_pol(st, pre_shop=True))
check("P1 pre-shop-v1 상품 자체 라벨(on_product=true) → ai_video · pass · prompt_version pre-shop-v1",
      r["decision"] == "ai_video" and r["verdict"] == "pass" and r["prompt_version"] == "pre-shop-v1" and r["reason"] == "on_product_label_only", str(r.get("reason")))
check("P2 pre-shop 프롬프트에 on_product 포함", "on_product" in st.prompt(0))
st = Stub(GOLD_PRE_SHOP_SIGN)
r = QG.pre_img_gate(prod_img, channel="commafinds", policy=qg_pol(st, pre_shop=True))
check("P3 pre-shop-v1 배경 간판(on_product=false) → motion_only · block", r["decision"] == "motion_only" and r["verdict"] == "block"
      and "off_product_text" in r["reason"], str(r.get("reason")))
st = Stub(GOLD_PRE_SHOP_NONE)
r = QG.pre_img_gate(prod_img, channel="comma", policy=qg_pol(st, pre_shop=True))
check("P4 pre-shop-v1 글자 0 → ai_video", r["decision"] == "ai_video" and r["reason"] == "no_readable_text")
st = Stub(GOLD_PRE_SHOP_PERSON)
r = QG.pre_img_gate(prod_img, channel="comma", policy=qg_pol(st, pre_shop=True))
check("P5 pre-shop-v1 사람 클로즈업 → motion_only", r["decision"] == "motion_only" and r["reason"] == "person_closeup")
st = Stub(GOLD_PRE_SHOP_MISSING)
r = QG.pre_img_gate(prod_img, channel="comma", policy=qg_pol(st, pre_shop=True))
check("P6 pre-shop-v1 on_product 판정 불가(필드 없음) → motion_only(fail-safe)", r["decision"] == "motion_only", str(r.get("reason")))
# QG_PRE_SHOP 기본 0 — 쇼핑 채널이어도 기존 pre-v1: 상품 라벨도 block
os.environ.pop("QG_PRE_SHOP", None)
check("P7 QG_PRE_SHOP 기본 0 → pre_shop_enabled() False", QG.pre_shop_enabled() is False)
st = Stub(GOLD_PRE_SHOP_LABEL)
r = QG.pre_img_gate(prod_img, channel="comma", policy=qg_pol(st))
check("P8 QG_PRE_SHOP=0 이면 기존 pre-v1 — 상품 라벨 글자도 motion_only · prompt_version pre-v1",
      r["decision"] == "motion_only" and r["prompt_version"] == "pre-v1" and "readable_text" in r["reason"], str(r.get("reason")))
# 게이트 OFF → 기존과 동일(skip)
r = QG.pre_img_gate(prod_img, channel="comma", policy={"enabled": False})
check("P9 QUALITY_GATE_ENABLED=0 → skipped ai_video(기존 동일)", r["skipped"] is True and r["decision"] == "ai_video")

# poll + 실제 post_pg4_gate(스텁 transport) 통합 — 쇼핑은 pg4-v2 로 불리게 된다
resume_calls.clear()
dbR = FakeDB()
prepR = FC.prepare(dbR, kind="shopping", channel="comma", target={"video_id": "vidR", "scene_idxs": [0]},
                   sources=[{"clip": 1, "scene_idx": 0, "orig": str(prod_img)}], snapshot={"video_id": "vidR"},
                   deadline_generate=iso(NOW), deadline_final=iso(NOW + FC.timedelta(hours=1)), now=NOW, policy=pol)
jidR = prepR["job_id"]
make_clip(ROOT / jidR / "clip_1.mp4", 8.0)
st = Stub(GOLD_POST7_PASS)
outR = FC.poll(dbR, now=NOW + FC.timedelta(seconds=30),
               policy={"enabled": True, "root": str(ROOT), "gate_policy": qg_pol(st)}, resume_fn=resume_stub, notify_fn=lambda t: None)
jR = FC._find(FC.load_queue(dbR)["jobs"], jidR)
check("G8 poll 통합 — 쇼핑 잡은 post_pg4_gate 를 pg4-v2(7종)로 호출 · pass → done",
      jR["status"] == "done" and jR["pg4"][0]["check_set"] == "pg4-v2" and jR["pg4"][0]["verdict"] == "pass"
      and "product_detail" in st.prompt(0), str(jR["pg4"][0].get("verdict")))
# 같은 통합에서 429 → unavailable → 그 컷 0원 대체 · 전단지 잡은 pg4-v1
resume_calls.clear()
dbF2 = FakeDB()
prepF2 = FC.prepare(dbF2, kind="flyer", channel="flyer", target={"flyer_id": "fy1", "scene_idxs": [0]},
                    sources=[{"clip": 1, "scene_idx": 0, "orig": str(prod_img)}], snapshot={"flyer_id": "fy1"},
                    deadline_generate=iso(NOW), deadline_final=iso(NOW + FC.timedelta(hours=1)), now=NOW, policy=pol)
jidF2 = prepF2["job_id"]
make_clip(ROOT / jidF2 / "clip_1.mp4", 8.0)
st2 = Stub(QG.GateHttpError("HTTP 429: quota", code=429))
outF2 = FC.poll(dbF2, now=NOW + FC.timedelta(seconds=30),
                policy={"enabled": True, "root": str(ROOT), "gate_policy": qg_pol(st2)}, resume_fn=resume_stub, notify_fn=lambda t: None)
jF2 = FC._find(FC.load_queue(dbF2)["jobs"], jidF2)
check("G9 poll 통합 — 전단지 잡은 pg4-v1 · 429 → unavailable → 그 컷 0원(post_motion_fallback) · note pg4_unavailable",
      jF2["pg4"][0]["check_set"] == "pg4-v1" and jF2["pg4"][0]["verdict"] == "unavailable"
      and jF2["pg4"][0]["gen_type"] == "post_motion_fallback" and jF2["pg4"][0]["note"] == "pg4_unavailable", str(jF2["pg4"][0].get("verdict")))
check("G10 429 재시도 3시도(모델 체인) 후 unavailable", len(st2.calls) == 3, str(len(st2.calls)))

# ================================================================ ⑨ 클립 씬 픽스처(ffmpeg 실실행)
import shorts_assembler as SA  # noqa: E402
import comma_shorts_layout as CL  # noqa: E402

os.environ.pop("ASSEMBLER_MEASURE_SINGLE", None)
fx = TMP / "clip_fixture"
fx.mkdir(exist_ok=True)
clip8 = make_clip(fx / "clip_1.mp4", 8.0, 720, 1280)
photo = Image.new("RGB", (1080, 1080), (90, 140, 190))
photo.save(fx / "photo.jpg")
font_path = SA.pick_font(None)
p = SA.Project(title="clipfx", style="comma", footer={"source": "정보 출처", "channel": "쉼표의자리"},
               cta={"label": "프로필 링크", "chip": "프로필 링크"})
sc0 = SA.Scene(text="첫 줄 자막\n둘째 줄 자막", tts=" ", image=str(fx / "photo.jpg"), clip=str(clip8),
               badge="특징", sub="가벼운 원단", head="한여름 침구")
sc1 = SA.Scene(text="둘째 장면 자막", tts=" ", image=str(fx / "photo.jpg"), badge="가격·개수")
sc0.length = 3.0
sc1.length = 2.5
p.scenes = [sc0, sc1]
SA.render_frames(p, p.scenes, fx, font_path, 1080, 1920, "쉼표의자리")
ov = Image.open(str(sc0.frame))
check("F1 클립 씬 프레임 = 투명 오버레이 RGBA 1080×1920 (중앙 투명)",
      ov.mode == "RGBA" and ov.size == (1080, 1920) and ov.getchannel("A").getpixel((540, 960)) == 0,
      f"{ov.mode} {ov.size}")
check("F2 정지 컷 프레임은 기존 RGB 그대로", Image.open(str(sc1.frame)).mode == "RGB")
out_mp4 = fx / "out.mp4"
SA.build_video_clips(p, p.scenes, fx, out_mp4, 30, None, 0.18, font_path, 1080, 1920, motion=True)
info = SA.ffprobe_video_info(out_mp4)
dur = SA.ffprobe_duration(out_mp4)
stream = json.loads(subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                    "stream=width,height,r_frame_rate,avg_frame_rate,codec_name,profile,level,pix_fmt",
                                    "-of", "json", str(out_mp4)], capture_output=True, text=True).stdout)["streams"][0]
check("F3 혼합(클립 3.0초 + 정지 2.5초) mp4 길이 5.5초 · 1080×1920",
      abs(dur - 5.5) <= 0.15 and info.get("video_codec") == "h264" and stream["width"] == 1080 and stream["height"] == 1920, f"{dur} {info}")
check("F4 fps 24 고정(r_frame_rate 24/1 · avg_frame_rate 24/1) · args fps 30 무시",
      stream["r_frame_rate"] == "24/1" and stream["avg_frame_rate"] == "24/1", f"{stream['r_frame_rate']} {stream['avg_frame_rate']}")
check("F5 H.264 Main L4.0 yuv420p(모바일 호환)", info.get("video_profile") == "Main" and int(info.get("video_level") or 0) == 40
      and info.get("pix_fmt") == "yuv420p", str(info))
check("F6 세그먼트 선변환 2개 + seg_list → concat -c copy(무음 remux 뒤 video_only 정리)",
      (fx / "seg_00.mp4").is_file() and (fx / "seg_01.mp4").is_file()
      and len((fx / "seg_list.txt").read_text(encoding="utf-8").splitlines()) == 2 and out_mp4.is_file()
      and '"-f", "concat", "-safe", "0", "-i", str(slist), "-c", "copy"' in (REPO / "scripts" / "shorts_assembler.py").read_text(encoding="utf-8"))
# 세그먼트 경계 프레임(1초=클립, 4초=정지) — 클립/정지 구분해서 뽑힘
f1 = fx / "f1.jpg"
subprocess.run([FFMPEG, "-y", "-v", "error", "-ss", "1.0", "-i", str(out_mp4), "-frames:v", "1", str(f1)], check=True)
check("F7 클립 구간 프레임 추출 성공(렌더 정상)", f1.is_file() and f1.stat().st_size > 5000)

# 실패 클립 → 그 컷 0원 모션 대체(원본 사진 + 오버레이 · 같은 코덱)
badclip = fx / "bad.mp4"
badclip.write_bytes(b"not a video")
p_bad = SA.Project(title="badfx", style="comma", footer={"source": "정보 출처", "channel": "쉼표의자리"},
                   cta={"label": "프로필 링크", "chip": "프로필 링크"})
sb0 = SA.Scene(text="첫 줄 자막\n둘째 줄 자막", tts=" ", image=str(fx / "photo.jpg"), clip=str(badclip),
               badge="특징", sub="가벼운 원단")
sb0.length = 2.0
p_bad.scenes = [sb0]
SA.render_frames(p_bad, p_bad.scenes, fx, font_path, 1080, 1920, None)
out_bad = fx / "out_bad.mp4"
SA.build_video_clips(p_bad, p_bad.scenes, fx, out_bad, 30, None, 0.18, font_path, 1080, 1920, motion=True)
check("F8 실패 클립 컷 → 0원 모션 대체 세그먼트로 전체 렌더 성공(2.0초)",
      out_bad.is_file() and abs(SA.ffprobe_duration(out_bad) - 2.0) <= 0.15, str(SA.ffprobe_duration(out_bad) if out_bad.is_file() else "x"))

# 8.0초 초과 가드 die · 짧은 클립 die
sc_over = SA.Scene(text="t", tts="t", image=str(fx / "photo.jpg"), clip=str(clip8))
sc_over.length = 8.5
raised = False
try:
    SA._validate_clip_scenes([sc_over])
except SystemExit:
    raised = True
check("V1 클립 씬 8.5초(>8.0) 하드 가드 → die(SystemExit)", raised)
sc_ok = SA.Scene(text="t", tts="t", image=str(fx / "photo.jpg"), clip=str(clip8))
sc_ok.length = 8.0
ok8 = True
try:
    SA._validate_clip_scenes([sc_ok])
except SystemExit:
    ok8 = False
check("V2 클립 씬 8.0초는 허용(경계)", ok8)
shortclip = make_clip(fx / "short.mp4", 3.0, 720, 1280)
sc_short = SA.Scene(text="t", tts="t", image=str(fx / "photo.jpg"), clip=str(shortclip))
sc_short.length = 5.0
raised = False
try:
    SA._validate_clip_scenes([sc_short])
except SystemExit:
    raised = True
check("V3 클립 길이(3.0초) < 장면 길이(5.0초) → die", raised)
# load_project: clip 파일 없으면 die · 있으면 파싱
sj = fx / "script_missing.json"
sj.write_text(json.dumps({"title": "t", "scenes": [{"text": "a", "tts": "a", "clip": "nope.mp4"}]}, ensure_ascii=False), encoding="utf-8")
ns = argparse.Namespace(demo=False, script=str(sj), voice=None, rate="-5%", volume="+0%", accent="#FFD400", bgm=None,
                        bgm_volume=None, style=None, pitch=None)
raised = False
try:
    SA.load_project(ns)
except SystemExit:
    raised = True
check("V4 scenes[].clip 파일 없음 → die", raised)
sj2 = fx / "script_ok.json"
sj2.write_text(json.dumps({"title": "t", "scenes": [{"text": "a", "tts": "a", "image": "photo.jpg", "clip": "clip_1.mp4"}]}, ensure_ascii=False), encoding="utf-8")
ns.script = str(sj2)
pj = SA.load_project(ns)
check("V5 scenes[].clip 있으면 Scene.clip 절대경로 파싱", str(pj.scenes[0].clip).endswith("clip_1.mp4") and pj.scenes[0].clip is not None)

# --fit 생략(에이전트·조립기 양쪽 정적 단언)
prod_src = (HERE / "mw_a1_producer.py").read_text(encoding="utf-8")
asm_src = (REPO / "scripts" / "shorts_assembler.py").read_text(encoding="utf-8")
check("V6 producer: _has_clip 있으면 elif _fit_enabled() 로 --fit 생략",
      'if _has_clip:' in prod_src and 'elif _fit_enabled():' in prod_src and '--fit-min' in prod_src)
check("V7 assembler: 클립 씬 있으면 메인 fit 루프 생략(and not _has_clip_scenes)",
      "and not _has_clip_scenes(p.scenes):" in asm_src)
check("V8 assembler: 세그먼트 타임아웃 120초 · 최대 8.0초 상수", SA.CLIP_SEG_TIMEOUT_S == 120.0 and SA.CLIP_MAX_SECONDS == 8.0 and SA.CLIP_FPS == 24)

# comma_overlay
ovl = CL.comma_overlay(1, {"text": "첫 줄 자막\n둘째 줄 자막", "badge": "특징", "sub": "가벼운 원단", "head": "한여름 침구"},
                       {"source": "정보 출처", "channel": "쉼표의자리"}, {"label": "프로필 링크", "chip": "프로필 링크"}, font_path)
check("V9 comma_overlay → RGBA 1080×1920 · 중앙 투명 · 글자 픽셀 존재",
      ovl.mode == "RGBA" and ovl.size == (1080, 1920) and ovl.getchannel("A").getpixel((540, 700)) == 0
      and sum(ovl.getchannel("A").histogram()[201:]) > 5000)
fr = CL.comma_frame(str(fx / "photo.jpg"), 1, {"text": "첫 줄\n둘째 줄", "badge": "특징"}, {"source": "출처", "channel": "채널"},
                    {"label": "프로필 링크"}, font_path)
check("V10 comma_frame 기본 동작 무변경(RGB 1080×1920) · layout_check PASS", fr.mode == "RGB" and fr.size == (1080, 1920)
      and CL.layout_check()["badge_y"] == 170)

# ================================================================ ⑩ 전단지 B1 · flyer_gen
fitems = [{"id": f"f{i}", "hub_slug": f"s{i}", "title": f"상품{i}", "partner": "coupang_travel", "price": p,
           "valid_until": "2027-02-28", "ongoing": False, "tracking_url": "https://link.coupang.com/a/x",
           "source_url": "https://trip.coupang.com/p/1", "official_media_url": "https://image.coupangcdn.com/x.jpg",
           "official_media_type": "image"} for i, p in enumerate([10000, 50000, 30000, 20000, 40000, 15000, 25000, 90000])]
alloc = FG.b1_allocation(fitems)
tot = FG.b1_totals(alloc)
check("B1 B1 배분 상위 2건(고단가) = 3클립", [a["flyer_id"] for a in alloc if a["tier"] == "top"] == ["f7", "f1"]
      and all(a["ai_clips"] == 3 and a["motion_cuts"] == 0 for a in alloc if a["tier"] == "top"))
check("B2 나머지 6건 = 1클립 AI + 모션 2컷", sum(1 for a in alloc if a["tier"] == "rest") == 6
      and all(a["ai_clips"] == 1 and a["motion_cuts"] == 2 for a in alloc if a["tier"] == "rest"))
check("B3 합계 = AI 12클립 + 모션 12컷 + 60크레딧", (tot["ai_clips"], tot["motion_cuts"], tot["credits"]) == (12, 12, 60), str(tot))
check("B4 수수료 추정 = 단가 × 3%(보수 최저)", FG.estimate_commission({"price": 90000, "partner": "coupang_travel"}) == 2700.0)
pgo = FG.pg_checks(fitems[0], "2027-01-06")
check("B5 PG-1~3 통과(주제·공식 이미지·가격·유효기간)", pgo["ok"] is True, str(pgo))
pgv = FG.pg_checks({**fitems[0], "official_media_type": "video", "official_media_url": ""}, "2027-01-06")
check("B6 PG-2 실물 영상(official_media_type=video)은 v1 제외 → 불통과", pgv["ok"] is False and any("pg2" in r for r in pgv["reasons"]), str(pgv["reasons"]))
pgexp = FG.pg_checks({**fitems[0], "valid_until": "2027-01-04"}, "2027-01-06")
check("B7 유효기간 지난 상품은 PG-3 불통과", pgexp["ok"] is False)
# OFF 이면 호출 0
dbO = FakeDB()
r = FG.run_gen(dbO, now=FC._as_kst("2027-01-06T06:35:00+09:00"), policy={"enabled": False})
check("B8 전단지 FLOW_CLIP_ENABLED=0 → skipped · DB/파일 0", r["status"] == "skipped" and dbO.calls == 0, str(r["status"]))
# build_flyer_script: 클립 1개만 pass 인 3컷 (top 잡 → 2컷 0원 모션)
snapF = {"flyer_id": "f7", "hub_slug": "s7", "item": fitems[7], "allocation": alloc[0],
         "candidates": [{"clip": n, "scene_idx": n - 1, "orig": str(fx / "photo.jpg")} for n in (1, 2, 3)],
         "motion_cuts": 0}
scF = FG.build_flyer_script(snapF, [{"clip": 1, "scene_idx": 0, "path": str(clip8), "gen_type": "ai"},
                                    {"clip": 2, "scene_idx": 1, "path": "", "gen_type": "post_motion_fallback"},
                                    {"clip": 3, "scene_idx": 2, "path": "", "gen_type": "post_motion_fallback"}])
check("B9 build_flyer_script: 3컷 · pass 컷만 clip · 실패 컷은 image 0원 모션",
      len(scF["scenes"]) == 3 and scF["scenes"][0].get("clip") == str(clip8)
      and "clip" not in scF["scenes"][1] and scF["scenes"][1].get("image") == str(fx / "photo.jpg"), str([list(s.keys()) for s in scF["scenes"]]))
check("B10 전단지 영상 경로 = hub-img/affiliate/<slug>-official-1.mp4", FG._video_rel({"hub_slug": "s7", "official_media_type": "image"}) == "hub-img/affiliate/s7-official-1.mp4")
# resume_flow_job: AI 클립 0개 → 0원 폴백(조립 0)
r = FG.resume_flow_job(dbO, {"kind": "flyer", "job_id": "f7-flyer", "snapshot": snapF}, [])
check("B11 전단지 resume — AI 클립 0개 → fallback_zero(0원 유지)", r["ok"] is False and r["status"] == "fallback_zero" and r["reason"] == "zero_ai_clips")
# resume: 조립·커밋은 run_fn·commit 주입 불가 → assemble_flyer_video 의 스크립트 산출까지만 단언(엔드포인트는 pilot 뒤 실측)
check("B12 전단지 3클립형 2개↑ 대체 → clip_set_decision hold(0원 전환)", QG.clip_set_decision(
    [{"action": "replace_clip_motion"}, {"action": "replace_clip_motion"}, {"action": "ready"}], total_clips=3)["decision"] == "hold")
check("B13 전단지 1클립형(6건) 1컷 대체 → zero_motion(0원 k)", QG.clip_set_decision(
    [{"action": "replace_clip_motion"}], total_clips=1)["decision"] == "zero_motion")

# ================================================================ 결과
shutil.rmtree(TMP, ignore_errors=True)
if fails:
    print(f"SELFCHECK FAIL {len(CHECKED) - len(fails)}/{len(CHECKED)}")
    for f in fails:
        print("FAIL:", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")

