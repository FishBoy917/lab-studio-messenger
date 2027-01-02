# -*- coding: utf-8 -*-
"""mw_flow_clip.py — 구글 플로우 '움직이는 영상' 반자동 큐 (flow-clip-v1 · 2027-01-02).

설계 근거: specs/2027-01-02-구글플로우-움직이는영상-서버연결-최소스펙-v1.0.md
  · 뮤즈 TASK-579 조건부 합의(필수 보완 6건) · 마크 자문 · 대표님 2027-01-02 16:52 KST 승인

구조 (B안 반자동 큐 · Flow 웹 자동 조작 0 · 새 테이블 0)
  ① 서버: `prepare()` → 소재 1080px JPG q82(≤300KB · 넘으면 q78 1회) 압축 → `public.lab_settings` key
     `flow.queue` JSON 큐에 잡 등록(`await_clip`). snapshot(대본·job·이미지)도 함께 저장.
  ② 루다(사람 속도·정상 UI): `state/flow_clips/<job_id>/source/clip{n}_1080.jpg` 업로드 →
     Veo 3.1 Lite 9:16 8초 생성 → `state/flow_clips/<job_id>/clip_{n}.mp4` + manifest.json 투입.
  ③ 서버 `poll()`(mw_routines.tick 끝 1회): drop 감지(sha256 · 같은 해시 재처리 0 · 최종선 뒤 늦은 클립 무시)
     → POST-PG4(`mw_quality_gate.post_pg4_gate` · 쇼핑 check_set="pg4-v2") → 컷 단위 pass 만 `ai`,
     fail·unavailable 는 그 컷 0원 모션(`post_motion_fallback`) → `clip_set_decision` →
     `resume_fn`(쇼핑=mw_a1_producer.resume_flow_job · 전단지=mw_flyer_gen.resume_flow_job) → done.

원칙
  · 플래그 `FLOW_CLIP_ENABLED` 기본 `0`(OFF). OFF 면 `enabled()` False · prepare/poll 은 DB·파일 접근 0 즉시 반환.
  · 상태 전이(한 방향): await_clip → clip_dropped → clips_ready / partial / fallback_zero → assembling → done
    (또는 fallback_zero · expired). `assembling`/`done`/terminal 잡은 재처리·재조립 금지(멱등).
  · 동시 쓰기 보호: 모듈 threading.Lock + 쓰기 직전 row 재조회 후 병합 → 랩 1문 upsert.
    밖(루다)은 큐를 쓰지 않는다 — drop 폴더 파일 + manifest.json 만.
  · 크레딧: 클립당 5(계획=5×컷) · 일 상한 185(WARN 148 · STOP 176) · 월 잔액 10,000 배분(90% WARN 9,000 ·
    95% STOP 9,500). STOP 이면 새 잡 등록 거부 · 연속 3클립 unavailable 이면 그날 조달 중단(queue.stop).
  · 정리: terminal 잡 24시간 뒤 제거 · 최근 50잡 유지 · `state/flow_clips/<job_id>/` 7일 보관.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from mw_core import KST, STATE_DIR, lit, log

FLAG_NAME = "FLOW_CLIP_ENABLED"
TRUTHY = ("1", "true", "on")
QUEUE_KEY = "flow.queue"
QUEUE_VERSION = 1
CLIP_VERSION = "flow-clip-v1"
PROMPT_VERSION = "flow-v1"

CREDITS_PER_CLIP = 5
CLIP_SECONDS = 8.0
MAX_CLIP_SECONDS = 8.0

SOURCE_LONG_SIDE = 1080
SOURCE_QUALITY = 82
SOURCE_RETRY_QUALITY = 78
SOURCE_MAX_BYTES = 300 * 1024

DONE_TTL_HOURS = 24
KEEP_JOBS = 50
DIR_TTL_DAYS = 7

SHOPPING_CHANNELS = ("comma", "commafinds")
FLYER_CHANNEL = "flyer"

DAY_CREDIT_CAP = 185
DAY_CREDIT_WARN = 148
DAY_CREDIT_STOP = 176
MONTH_CREDIT_BALANCE = 10000
MONTH_WARN_PCT = 90
MONTH_STOP_PCT = 95

ACTIVE_STATES = ("await_clip", "clip_dropped", "clips_ready", "partial", "fallback_zero")
TERMINAL_STATES = ("done", "fallback_zero", "expired")
NO_REPROCESS_STATES = ("assembling", "done", "expired")

_LOCK = threading.Lock()


# ---------------------------------------------------------------- 공통
def enabled(policy: dict | None = None) -> bool:
    """FLOW_CLIP_ENABLED 기본 0(OFF). 1|true|on 일 때만 켜진다. policy.enabled 로 시험 강제 가능."""
    if isinstance(policy, dict) and policy.get("enabled") is not None:
        value = policy.get("enabled")
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in TRUTHY
    return str(os.environ.get(FLAG_NAME, "0") or "0").strip().lower() in TRUTHY


def root_dir(policy: dict | None = None) -> Path:
    """drop 폴더 뿌리 — env FLOW_CLIP_ROOT 또는 STATE_DIR/flow_clips (정식 경로: worker/state/flow_clips)."""
    pol = policy if isinstance(policy, dict) else {}
    raw = str(pol.get("root") or os.environ.get("FLOW_CLIP_ROOT") or "").strip()
    if raw:
        return Path(raw)
    try:
        base = Path(STATE_DIR)
    except Exception:  # noqa: BLE001
        base = Path("state")
    return base / "flow_clips"


def _as_kst(now=None) -> datetime:
    if now is None:
        return datetime.now(KST)
    if isinstance(now, str):
        try:
            now = datetime.fromisoformat(now.replace("Z", "+00:00"))
        except ValueError:
            now = datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _iso(dt) -> str:
    return _as_kst(dt).isoformat(timespec="seconds")


def _parse_dt(value) -> datetime | None:
    if isinstance(value, datetime):
        return _as_kst(value)
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return _as_kst(datetime.fromisoformat(raw.replace("Z", "+00:00")))
    except ValueError:
        return None


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(str(path), "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data:
        value = data[0].get("rows") if isinstance(data[0], dict) else None
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        if isinstance(value, list):
            return value
        return data
    return []


# ---------------------------------------------------------------- 큐 저장(lab_settings key='flow.queue')
def _empty_queue() -> dict:
    return {"v": QUEUE_VERSION, "jobs": [], "stop": None, "updated_at": ""}


def load_queue(db, policy: dict | None = None) -> dict:
    """lab_settings['flow.queue'] 읽기 — 없으면 빈 큐. DB 오류는 빈 큐(호출부가 다음 tick 재시도)."""
    try:
        rows = _rows(db, "select value from public.lab_settings where key = " + lit(QUEUE_KEY) + " limit 1")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[플로우 클립] 큐 조회 실패: {str(error)[:120]}")
        return _empty_queue()
    if rows and isinstance(rows[0], dict):
        value = rows[0].get("value")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = {}
        if isinstance(value, dict):
            q = dict(value)
            if not isinstance(q.get("jobs"), list):
                q["jobs"] = []
            q.setdefault("v", QUEUE_VERSION)
            q.setdefault("stop", None)
            return q
    return _empty_queue()


def _save_queue_raw(db, queue: dict) -> None:
    """1문 upsert — 호출자는 반드시 _LOCK 안에서 '쓰기 직전 재조회한 큐'를 넘긴다."""
    queue["v"] = QUEUE_VERSION
    queue["jobs"] = list(queue.get("jobs") or [])
    db.q("insert into public.lab_settings (key, value, updated_at, updated_by) values ("
         + lit(QUEUE_KEY) + ", " + lit(json.dumps(queue, ensure_ascii=False, default=str)) + "::jsonb, now(), 'flow_clip') "
         "on conflict (key) do update set value = excluded.value, updated_at = now(), updated_by = excluded.updated_by")


def update_queue(db, fn, *, policy: dict | None = None) -> dict:
    """동시 쓰기 보호 — _LOCK 안에서 row 를 다시 읽고 fn(queue) 를 적용한 뒤 1문으로 저장한다."""
    with _LOCK:
        queue = load_queue(db, policy=policy)
        out = fn(queue)
        _save_queue_raw(db, queue)
        return out if out is not None else queue


def _find(jobs: list, job_id: str) -> dict | None:
    for job in jobs or []:
        if isinstance(job, dict) and str(job.get("job_id") or "") == str(job_id):
            return job
    return None


def _set_status(job: dict, status: str, now, note: str = "") -> None:
    prev = str(job.get("status") or "")
    job["status"] = status
    job["updated_at"] = _iso(now)
    events = job.get("events") if isinstance(job.get("events"), list) else []
    ev = {"from": prev, "to": status, "at": _iso(now)}
    if note:
        ev["note"] = str(note)[:200]
    events.append(ev)
    job["events"] = events[-30:]


# ---------------------------------------------------------------- 소재 압축(1080px JPG q82 ≤300KB → q78 1회)
def compress_source(src_path, dst_path, *, long_side: int = SOURCE_LONG_SIDE, quality: int = SOURCE_QUALITY,
                    retry_quality: int = SOURCE_RETRY_QUALITY, max_bytes: int = SOURCE_MAX_BYTES) -> dict:
    """원본 → 긴 변 1080px(비율 유지 · 크롭/패드 금지) JPG q82 · 300KB 넘으면 q78 재인코딩 1회."""
    from PIL import Image, ImageOps

    src = Path(str(src_path))
    dst = Path(str(dst_path))
    dst.parent.mkdir(parents=True, exist_ok=True)
    orig_raw = src.read_bytes()
    orig_sha = hashlib.sha256(orig_raw).hexdigest()
    with Image.open(str(src)) as im0:
        im = ImageOps.exif_transpose(im0).convert("RGB")
        w0, h0 = im.size
        longest = max(w0, h0)
        if longest > int(long_side):
            scale = float(long_side) / float(longest)
            im = im.resize((max(1, int(round(w0 * scale))), max(1, int(round(h0 * scale)))), Image.LANCZOS)
        used_q = int(quality)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=used_q, optimize=True)
        raw = buf.getvalue()
        retried = False
        if len(raw) > int(max_bytes) and int(retry_quality) < int(quality):
            used_q = int(retry_quality)
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=used_q, optimize=True)
            raw = buf.getvalue()
            retried = True
        dst.write_bytes(raw)
        w, h = im.size
    return {"path": str(dst), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
            "w": int(w), "h": int(h), "q": used_q, "retried_q": retried,
            "over_limit": bool(len(raw) > int(max_bytes)),
            "orig_sha256": orig_sha, "orig_bytes": len(orig_raw), "orig_w": int(w0), "orig_h": int(h0)}


# ---------------------------------------------------------------- 고정 프롬프트(flow-v1)
_COMMON_KO = ("상품(제품) 자체는 형태·색·로고·라벨·문자·개수·배치를 1프레임도 바꾸지 마세요. "
              "움직임은 빛·그림자·커튼·바람·먼지·배경·수면·아주 느린 카메라 푸시인만 허용합니다. "
              "새 물건·사람·글자·로고를 추가하지 말고, 크롭·확대 없이 상품 전체가 화면 안에 있게 해 주세요. "
              "오른쪽 아래 120px 모서리는 비워 주세요. 8초.")
_COMMON_EN = ("Do NOT change the product itself in any way — shape, color, logo, label, text, count or placement "
              "must stay identical on every frame. Only ambient motion is allowed: light, shadows, curtains, breeze, dust, "
              "background, water surface, or a very slow camera push-in. Do not add new objects, people, text or logos. "
              "No cropping or zooming — keep the whole product in frame. Keep the bottom-right 120px corner empty. 8 seconds.")

PROMPT_TEMPLATES = {
    ("shopping", "hook"): (
        "첨부 사진을 첫 프레임 그대로 사용해 세로 9:16 실사 영상을 만들어 주세요. "
        "상품 전체가 한눈에 보이는 훅 장면입니다 — 주변의 빛과 공간만 천천히 살아 움직이게 해 주세요. " + _COMMON_KO,
        "Create a vertical 9:16 live-action video using the attached photo as the exact first frame. "
        "This is the opening hook shot showing the whole product — let only the surrounding light and space come "
        "gently alive. " + _COMMON_EN,
    ),
    ("shopping", "feature"): (
        "첨부 사진을 첫 프레임 그대로 사용해 세로 9:16 실사 영상을 만들어 주세요. "
        "상품의 특징이 보이는 디테일 장면입니다 — 상품은 한 점도 움직이지 않게 고정하고, 소재의 결·배경의 빛과 공기만 "
        "아주 천천히 움직이게 해 주세요. " + _COMMON_KO,
        "Create a vertical 9:16 live-action video using the attached photo as the exact first frame. "
        "This is a feature detail shot — keep the product completely still and let only the material texture and the "
        "background light and air move very slowly. " + _COMMON_EN,
    ),
    ("flyer", "place"): (
        "첨부 사진을 첫 프레임 그대로 사용해 세로 9:16 실사 영상을 만들어 주세요. "
        "같은 장소를 천천히 비추는 영상입니다 — 건물·풀·슬라이드·산책로 등 장소의 형태·색·배치는 그대로 유지하고, "
        "수면의 잔물결·수증기·나뭇잎·조명의 반짝임·아주 느린 카메라 푸시인만 허용합니다. "
        "새 물건·사람·글자·로고를 추가하지 말고, 크롭·확대 없이 전체 모습을 유지해 주세요. "
        "오른쪽 아래 120px 모서리는 비워 주세요. 8초.",
        "Create a vertical 9:16 live-action video using the attached photo as the exact first frame. "
        "A slow, steady look at the same place — keep the buildings, pools, slides and paths identical in shape, color "
        "and layout; allow only gentle ripples, steam, leaves, twinkling lights or a very slow camera push-in. "
        "Do not add new objects, people, text or logos. No cropping or zooming — keep the whole scene in frame. "
        "Keep the bottom-right 120px corner empty. 8 seconds.",
    ),
}


def flow_prompts(kind: str, scene_idxs: list) -> list:
    """컷별 고정 프롬프트(flow-v1) — clip 번호는 1부터."""
    out = []
    for n, idx in enumerate(scene_idxs or [], 1):
        if str(kind) == "shopping":
            key = "hook" if int(idx) == 0 else "feature"
        else:
            key = "place"
        ko, en = PROMPT_TEMPLATES.get((str(kind), key)) or PROMPT_TEMPLATES[("flyer", "place")]
        out.append({"clip": n, "scene_idx": int(idx), "version": PROMPT_VERSION, "ko": ko, "en": en})
    return out


# ---------------------------------------------------------------- 마감 시각
def shopping_deadlines(channel: str, now=None, job: dict | None = None) -> dict:
    """쇼핑 마감 — 슬롯 공개 −45분 생성 착수 / −30분 최종선(drop·조립·검수·게시 포함)."""
    now = _as_kst(now)
    pub = _parse_dt((job or {}).get("publish_at"))
    if pub is None:
        cands = []
        try:
            from mw_shop_queue import TRAIN_SPECS
            for t in TRAIN_SPECS or []:
                if str(t.get("channel") or "") != str(channel):
                    continue
                parts = str(t.get("publish_at") or "00:00").split(":")
                hh, mm = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
                dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                if dt <= now:
                    dt = dt + timedelta(days=1)
                cands.append(dt)
        except Exception:  # noqa: BLE001
            cands = []
        pub = min(cands) if cands else now + timedelta(hours=2)
    return {"publish_at": _iso(pub),
            "deadline_generate": _iso(pub - timedelta(minutes=45)),
            "deadline_final": _iso(pub - timedelta(minutes=30))}


def flyer_deadlines(now=None, day: str | None = None) -> dict:
    """전단지 마감 — 06:35 생성 착수 / 07:40 최종선(07:45 flyer-daily 전)."""
    now = _as_kst(now)
    d = str(day or now.date().isoformat())[:10]
    base = datetime(int(d[:4]), int(d[5:7]), int(d[8:10]), tzinfo=KST)
    gen = base.replace(hour=6, minute=35, second=0)
    fin = base.replace(hour=7, minute=40, second=0)
    pub = base.replace(hour=7, minute=45, second=0)
    return {"publish_at": _iso(pub), "deadline_generate": _iso(gen), "deadline_final": _iso(fin)}


# ---------------------------------------------------------------- 크레딧
def _credits_of(job: dict) -> dict:
    c = job.get("credits") if isinstance(job.get("credits"), dict) else {}
    return {"planned": int(c.get("planned") or 0), "used": int(c.get("used") or 0)}


def credits_summary(queue: dict, now=None) -> dict:
    """일·월 크레딧 집계 — 일 상한 185(WARN 148·STOP 176) · 월 잔액 10,000 배분(90% WARN·95% STOP)."""
    now = _as_kst(now)
    day = now.date().isoformat()
    month = day[:7]
    day_used = day_reserved = 0
    month_used = month_reserved = 0
    for job in (queue.get("jobs") or []):
        if not isinstance(job, dict):
            continue
        cr = _credits_of(job)
        created = str(job.get("created_at") or "")
        st = str(job.get("status") or "")
        active = st not in ("done", "fallback_zero", "expired")
        if created[:10] == day:
            day_used += cr["used"]
            if active:
                day_reserved += max(0, cr["planned"] - cr["used"])
        if created[:7] == month:
            month_used += cr["used"]
            if active:
                month_reserved += max(0, cr["planned"] - cr["used"])
    day_total = day_used + day_reserved
    month_total = month_used + month_reserved
    month_warn = int(MONTH_CREDIT_BALANCE * MONTH_WARN_PCT / 100)
    month_stop = int(MONTH_CREDIT_BALANCE * MONTH_STOP_PCT / 100)
    stop_today = (queue.get("stop") or {}) if isinstance(queue.get("stop"), dict) else {}
    return {
        "day": day, "month": month,
        "day_used": day_used, "day_reserved": day_reserved, "day_total": day_total,
        "day_cap": DAY_CREDIT_CAP, "day_warn": DAY_CREDIT_WARN, "day_stop": DAY_CREDIT_STOP,
        "day_warn_hit": day_total >= DAY_CREDIT_WARN, "day_stop_hit": day_total >= DAY_CREDIT_STOP,
        "month_used": month_used, "month_reserved": month_reserved, "month_total": month_total,
        "month_balance": MONTH_CREDIT_BALANCE, "month_warn": month_warn, "month_stop": month_stop,
        "month_warn_hit": month_total >= month_warn, "month_stop_hit": month_total >= month_stop,
        "stop_today": str(stop_today.get("date") or "") == day, "stop": stop_today,
    }


def can_plan(queue: dict, planned: int, now=None) -> dict:
    """새 잡 등록 가능? — 그날 조달 중단·일 STOP·월 STOP 이면 거부(fail-closed)."""
    cs = credits_summary(queue, now)
    base = {"ok": True, "reason": "", "limits": cs}
    if cs["stop_today"]:
        return {**base, "ok": False, "reason": "day_stop_" + str((cs.get("stop") or {}).get("reason") or "flow")}
    if int(cs["day_total"]) + int(planned) > DAY_CREDIT_STOP:
        return {**base, "ok": False, "reason": "day_credit_stop"}
    if int(cs["month_total"]) + int(planned) > int(cs["month_stop"]):
        return {**base, "ok": False, "reason": "month_credit_stop"}
    return base


# ---------------------------------------------------------------- 준비(prepare)
def _source_for_clip(job: dict, clip: int) -> dict | None:
    for src in (job.get("sources") or []):
        if isinstance(src, dict) and int(src.get("clip") or 0) == int(clip):
            return src
    return None


def prepare(db, *, kind: str, channel: str, target: dict, sources: list, prompts: list | None = None,
            snapshot: dict | None = None, deadline_generate: str = "", deadline_final: str = "",
            planned_credits: int | None = None, job_id: str = "", now=None,
            policy: dict | None = None, root=None, gate_fn=None) -> dict:
    """AI 클립 잡 1개 등록 — 소재 압축 → `flow.queue`(lab_settings) 저장. 멱등(같은 job_id 1번만).

    FLOW_CLIP_ENABLED=0 이면 즉시 `{ok:False, skipped:True, reason:'flow_clip_off'}` (DB·파일 접근 0).
    반환: {ok, job_id, job, existing}
    """
    if not enabled(policy):
        return {"ok": False, "skipped": True, "reason": "flow_clip_off", "job_id": "", "job": {}}
    now = _as_kst(now)
    target = target if isinstance(target, dict) else {}
    vid = str(target.get("video_id") or target.get("flyer_id") or "").strip()
    jid = str(job_id or (f"{vid}-{kind}" if vid else "")).strip()
    if not jid or not vid:
        return {"ok": False, "reason": "target_id_missing", "job_id": jid, "job": {}}
    pol = dict(policy or {})
    if root is not None:
        pol["root"] = str(root)
    rootp = root_dir(pol)
    src_dir = rootp / jid / "source"
    src_dir.mkdir(parents=True, exist_ok=True)
    out_sources = []
    for i, s in enumerate(sources or [], 1):
        if not isinstance(s, dict):
            continue
        n = int(s.get("clip") or i)
        idx = int(s.get("scene_idx") if s.get("scene_idx") is not None else (i - 1))
        orig = str(s.get("orig") or "").strip()
        if not orig or not Path(orig).is_file():
            return {"ok": False, "reason": "source_missing", "job_id": jid, "clip": n, "orig": orig}
        dst = src_dir / f"clip{n}_1080.jpg"
        comp = compress_source(orig, dst)
        out_sources.append({
            "clip": n, "scene_idx": idx, "orig": orig, "orig_sha256": comp["orig_sha256"],
            "upload": f"state/flow_clips/{jid}/source/clip{n}_1080.jpg",
            "bytes": comp["bytes"], "sha256": comp["sha256"], "w": comp["w"], "h": comp["h"], "q": comp["q"],
        })
    if not out_sources:
        return {"ok": False, "reason": "no_sources", "job_id": jid, "job": {}}
    planned = int(planned_credits if planned_credits is not None else CREDITS_PER_CLIP * len(out_sources))
    prompts_list = list(prompts or []) or flow_prompts(kind, [s["scene_idx"] for s in out_sources])

    with _LOCK:
        queue = load_queue(db, policy=pol)
        jobs = queue.get("jobs") if isinstance(queue.get("jobs"), list) else []
        queue["jobs"] = jobs
        ex = _find(jobs, jid)
        if ex is not None:
            st = str(ex.get("status") or "")
            if st in ("assembling", "done", "expired", "clip_dropped", "clips_ready", "partial"):
                return {"ok": True, "job_id": jid, "job": ex, "existing": True}
            # await_clip 재호출 — 있으면 갱신(새 잡 0 · 멱등)
            ex["sources"] = out_sources
            ex["prompts"] = prompts_list
            if isinstance(snapshot, dict):
                ex["snapshot"] = snapshot
            if deadline_generate:
                ex["deadline_generate"] = str(deadline_generate)
            if deadline_final:
                ex["deadline_final"] = str(deadline_final)
            cr = _credits_of(ex)
            cr["planned"] = max(cr["planned"], planned)
            ex["credits"] = cr
            ex["updated_at"] = _iso(now)
            _save_queue_raw(db, queue)
            return {"ok": True, "job_id": jid, "job": ex, "existing": True}
        cap = can_plan(queue, planned, now)
        if not cap.get("ok"):
            return {"ok": False, "reason": cap.get("reason") or "credit_stop", "job_id": jid, "job": {},
                    "limits": cap.get("limits") or {}}
        job = {
            "job_id": jid, "kind": str(kind), "channel": str(channel), "target": target,
            "status": "await_clip", "created_at": _iso(now), "updated_at": _iso(now),
            "deadline_generate": str(deadline_generate or ""), "deadline_final": str(deadline_final or ""),
            "sources": out_sources, "prompts": prompts_list,
            "drops": [], "pg4": [], "credits": {"planned": planned, "used": 0},
            "snapshot": snapshot if isinstance(snapshot, dict) else {},
            "clip_results": [], "events": [{"from": "", "to": "await_clip", "at": _iso(now)}],
            "pg4_streak": 0, "resume_attempts": 0, "last_error": "", "result": {},
        }
        jobs.append(job)
        queue["updated_at"] = _iso(now)
        _prune(queue, now)
        _save_queue_raw(db, queue)
        return {"ok": True, "job_id": jid, "job": copy.deepcopy(job), "existing": False}


def pass_clips(job: dict) -> dict:
    """PG-4 pass(ai) 기록이 있는 클립만 {scene_idx: mp4 경로} 로 — 이전에 이미 drop 이 있던 경우 재사용."""
    out = {}
    for rec in (job or {}).get("pg4") or []:
        if not isinstance(rec, dict):
            continue
        if str(rec.get("verdict") or "") == "pass" and str(rec.get("gen_type") or "") == "ai":
            path = str(rec.get("clip_path") or "")
            if path and Path(path).is_file():
                out[int(rec.get("scene_idx") if rec.get("scene_idx") is not None else 0)] = path
    return out


# ---------------------------------------------------------------- PG-4 판정(컷 단위)
def _gate_policy(policy: dict | None) -> dict:
    pol = policy if isinstance(policy, dict) else {}
    gp = pol.get("gate_policy")
    return dict(gp) if isinstance(gp, dict) else {}


def _run_post_gate(job: dict, drop: dict, ref_path: str, gate_fn, policy: dict | None, now) -> dict:
    """클립 1개 POST-PG4 — pass → ai · fail/unavailable → 그 컷 0원 모션(post_motion_fallback)."""
    check_set = "pg4-v2" if str(job.get("kind") or "") == "shopping" else "pg4-v1"
    raw = {}
    err = ""
    try:
        if gate_fn is not None:
            raw = gate_fn(str(drop.get("path") or ""), str(ref_path or ""), check_set=check_set) or {}
        else:
            import mw_quality_gate as QG
            raw = QG.post_pg4_gate(drop.get("path"), ref_path, policy=_gate_policy(policy), check_set=check_set) or {}
    except Exception as error:  # noqa: BLE001 — 판정 불가 = 그 컷 0원 대체(fail-closed)
        err = f"{type(error).__name__}: {str(error)[:160]}"
        raw = {"verdict": "unavailable", "action": "hold", "reason": "unavailable: " + err}
    verdict = str(raw.get("verdict") or "").strip().lower()
    action = str(raw.get("action") or "").strip().lower()
    if verdict == "pass" and action == "ready":
        rec_verdict, gen_type, clip_action, note = "pass", "ai", "ready", ""
    elif verdict == "fail":
        rec_verdict, gen_type, clip_action, note = "fail", "post_motion_fallback", "replace_clip_motion", ""
    else:
        # unavailable · hold · skipped(gate off) → AI 클립으로 쓰지 않는다(그 컷만 0원 모션 · 뮤즈 P3 통일)
        rec_verdict, gen_type, clip_action, note = "unavailable", "post_motion_fallback", "replace_clip_motion", "pg4_unavailable"
    return {
        "clip": int(drop.get("clip") or 0), "scene_idx": int(drop.get("scene_idx") if drop.get("scene_idx") is not None else 0),
        "clip_sha256": str(drop.get("sha256") or ""), "clip_path": str(drop.get("path") or ""),
        "ref_image": str(ref_path or ""), "check_set": check_set,
        "verdict": rec_verdict, "action": clip_action, "gen_type": gen_type,
        "checks": raw.get("checks") if isinstance(raw.get("checks"), dict) else {},
        "fail_count": int(raw.get("fail_count") or 0),
        "prompt_version": str(raw.get("prompt_version") or ""), "model": str(raw.get("model") or ""),
        "tokens": raw.get("tokens") if isinstance(raw.get("tokens"), dict) else {"in": 0, "out": 0},
        "elapsed_s": float(raw.get("elapsed_s") or 0.0),
        "reason": str(raw.get("reason") or err or "")[:240], "note": note, "at": _iso(now),
    }


def _pg4_for(job: dict, drop: dict) -> dict | None:
    for rec in (job.get("pg4") or []):
        if isinstance(rec, dict) and int(rec.get("clip") or 0) == int(drop.get("clip") or 0) \
                and str(rec.get("clip_sha256") or "") == str(drop.get("sha256") or ""):
            return rec
    return None


def _latest_drop(job: dict, clip: int) -> dict | None:
    """그 컷의 최신 drop — 재생성(다른 sha)이면 나중에 떨어진 파일이 이전 것을 대체한다."""
    found = None
    for d in (job.get("drops") or []):
        if isinstance(d, dict) and int(d.get("clip") or 0) == int(clip):
            found = d
    return found


def _decided_all(job: dict) -> bool:
    expected = [int(s.get("clip") or 0) for s in (job.get("sources") or []) if isinstance(s, dict)]
    if not expected:
        return False
    for n in expected:
        drop = _latest_drop(job, n)
        if not drop or _pg4_for(job, drop) is None:
            return False
    return True


def _decide(job: dict, expected: list) -> str:
    """컷 결과 → 잡 판정(full/partial_replace/zero_motion/hold) → 상태 이름."""
    import mw_quality_gate as QG

    results = []
    for n in expected:
        drop = _latest_drop(job, n)
        rec = _pg4_for(job, drop) if drop else None
        if rec and rec.get("verdict") == "pass":
            results.append({"clip": n, "action": "ready", "gen_type": "ai"})
        else:
            results.append({"clip": n, "action": "replace_clip_motion", "gen_type": "post_motion_fallback"})
    decision = QG.clip_set_decision(results, total_clips=len(expected))
    job["decision"] = decision
    if decision.get("decision") == "full":
        return "clips_ready"
    if decision.get("decision") == "partial_replace":
        return "partial"
    return "fallback_zero"      # zero_motion · hold(3클립 2개↑ 대체) → 그 건 0원 전환


def _clips_payload(job: dict, now) -> list:
    """resume_fn 에 넘기는 컷 목록 — pass 는 ai(mp4 경로) · 나머지는 0원 모션(post_motion_fallback)."""
    out = []
    for src in (job.get("sources") or []):
        if not isinstance(src, dict):
            continue
        n = int(src.get("clip") or 0)
        drop = _latest_drop(job, n)
        rec = _pg4_for(job, drop) if drop else None
        if rec and rec.get("verdict") == "pass":
            out.append({"clip": n, "scene_idx": int(src.get("scene_idx") if src.get("scene_idx") is not None else n - 1),
                        "path": str(rec.get("clip_path") or ""), "gen_type": "ai",
                        "pg4": {"verdict": "pass", "prompt_version": rec.get("prompt_version") or ""}})
        else:
            out.append({"clip": n, "scene_idx": int(src.get("scene_idx") if src.get("scene_idx") is not None else n - 1),
                        "path": "", "gen_type": "post_motion_fallback",
                        "pg4": {"verdict": (rec or {}).get("verdict") or "unavailable",
                                "reason": (rec or {}).get("reason") or "no_clip"}})
    job["clip_results"] = out
    return out


# ---------------------------------------------------------------- drop 감지 · manifest
def _read_manifest(job_dir: Path) -> dict:
    """루다가 기록한 manifest.json(파일럿 manifest 와 같은 스키마) — 크레딧 잔액 전후·클립별 소요 초·모델."""
    p = job_dir / "manifest.json"
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(data, dict):
        return {}
    gen = data.get("generation") if isinstance(data.get("generation"), dict) else {}
    clips = data.get("clips") if isinstance(data.get("clips"), list) else []
    return {
        "schema": str(data.get("schema") or ""),
        "model": str(gen.get("model") or ""),
        "credits_per_clip": int(gen.get("credits_per_clip") or CREDITS_PER_CLIP),
        "credits_planned": int(gen.get("credits_planned") or 0),
        "credits_used_total": int(gen.get("credits_used_total") or 0),
        "credit_balance_before": gen.get("credit_balance_before"),
        "credit_balance_after": gen.get("credit_balance_after"),
        "clips": [{"clip": int(c.get("clip") or 0), "output": str(c.get("output") or ""),
                   "elapsed_s": c.get("elapsed_s")} for c in clips if isinstance(c, dict)],
    }


def _scan_drops(job: dict, rootp: Path, deadline_final: datetime | None) -> list:
    """`state/flow_clips/<job_id>/clip_{n}.mp4` 감지 — sha256 기록 후 같은 해시 재처리 0 · 최종선 뒤 늦은 클립 무시."""
    job_dir = rootp / str(job.get("job_id") or "")
    added = []
    deadline_ts = deadline_final.timestamp() if deadline_final is not None else None
    for src in (job.get("sources") or []):
        if not isinstance(src, dict):
            continue
        n = int(src.get("clip") or 0)
        if n <= 0:
            continue
        p = job_dir / f"clip_{n}.mp4"
        if not p.is_file():
            continue
        try:
            stt = p.stat()
        except OSError:
            continue
        if stt.st_size <= 0:
            continue
        if deadline_ts is not None and float(stt.st_mtime) > deadline_ts + 1.0:
            continue        # 최종선 뒤 도착한 클립 — 읽지 않는다
        sha = _file_sha256(p)
        drops = job.get("drops") if isinstance(job.get("drops"), list) else []
        if any(isinstance(d, dict) and int(d.get("clip") or 0) == n and str(d.get("sha256") or "") == sha for d in drops):
            continue
        if any(isinstance(g, dict) and int(g.get("clip") or 0) == n and str(g.get("clip_sha256") or "") == sha
               for g in (job.get("pg4") or [])):
            continue
        drop = {"clip": n, "scene_idx": int(src.get("scene_idx") if src.get("scene_idx") is not None else n - 1),
                "path": str(p), "sha256": sha, "bytes": int(stt.st_size),
                "dropped_at": _iso(datetime.fromtimestamp(float(stt.st_mtime), tz=KST))}
        drops.append(drop)
        job["drops"] = drops
        added.append(drop)
    return added


def _update_credits_from_drops(job: dict, rootp: Path) -> None:
    cr = _credits_of(job)
    manifest = _read_manifest(rootp / str(job.get("job_id") or ""))
    if manifest:
        job["manifest"] = manifest
        used = int(manifest.get("credits_used_total") or 0)
        job["credits"] = {"planned": cr["planned"], "used": max(used, cr["used"])}
    else:
        used = CREDITS_PER_CLIP * len(job.get("drops") or [])
        job["credits"] = {"planned": cr["planned"], "used": max(used, cr["used"])}


# ---------------------------------------------------------------- 알림 · resume 연결
def _notify_main(db, text: str) -> None:
    try:
        from mw_routine_handlers import insert_reply
        insert_reply(db, "ruda", str(text)[:900], None)
    except Exception as error:  # noqa: BLE001
        log("WARN", f"[플로우 클립] 알림 실패: {str(error)[:120]}")


def _default_resume(db, job: dict, clips: list) -> dict:
    kind = str(job.get("kind") or "")
    if kind == "shopping":
        from mw_a1_producer import resume_flow_job
        return resume_flow_job(db, job, clips) or {}
    if kind == "flyer":
        from mw_flyer_gen import resume_flow_job
        return resume_flow_job(db, job, clips) or {}
    return {"ok": False, "status": "fallback_zero", "reason": "unknown_kind:" + kind}


# ---------------------------------------------------------------- poll(tick 끝 1회)
def poll(db, now=None, *, policy: dict | None = None, gate_fn=None, resume_fn=None, notify_fn=None,
         root=None, dry_run: bool = False) -> dict:
    """60초 tick 끝 1회 — 대기 잡 drop 감지 → POST-PG4 → 판정 → resume(조립·게시) → done.

    FLOW_CLIP_ENABLED=0 이면 즉시 `{skipped: True, reason: 'flow_clip_off', calls: 0}` (DB·파일 0).
    """
    out = {"skipped": False, "reason": "", "checked": 0, "dropped": 0, "passed": 0, "failed": 0,
           "unavailable": 0, "expired": [], "resumed": [], "done": [], "notified": [], "errors": []}
    if not enabled(policy):
        out.update({"skipped": True, "reason": "flow_clip_off", "calls": 0})
        return out
    now = _as_kst(now)
    pol = dict(policy or {})
    if root is not None:
        pol["root"] = str(root)
    rootp = root_dir(pol)

    def _notify(text: str) -> None:
        out["notified"].append(str(text)[:120])
        try:
            if notify_fn is not None:
                notify_fn(text)
            else:
                _notify_main(db, text)
        except Exception as error:  # noqa: BLE001
            out["errors"].append("notify: " + str(error)[:120])

    to_resume: list = []
    # ---------- 1단계: _LOCK 안에서 큐 재조회 → drop·PG-4·판정 → assembling 표시 후 저장
    with _LOCK:
        queue = load_queue(db, policy=pol)
        jobs = queue.get("jobs") if isinstance(queue.get("jobs"), list) else []
        queue["jobs"] = jobs
        changed = False
        stop = queue.get("stop") if isinstance(queue.get("stop"), dict) else {}
        stopped_today = str(stop.get("date") or "") == now.date().isoformat()
        for job in list(jobs):
            if not isinstance(job, dict):
                continue
            jid = str(job.get("job_id") or "")
            st = str(job.get("status") or "")
            if not jid or st in ("assembling",) or st in TERMINAL_STATES:
                continue
            out["checked"] += 1
            deadline_final = _parse_dt(job.get("deadline_final"))
            deadline_passed = bool(deadline_final and now >= deadline_final)

            # ⑴ drop 감지(최종선 뒤 mtime 은 무시) — terminal/assembling 은 위에서 이미 건너뜀(늦은 클립 무시)
            if st in ("await_clip", "clip_dropped"):
                added = _scan_drops(job, rootp, deadline_final)
                if added:
                    out["dropped"] += len(added)
                    changed = True
                    _update_credits_from_drops(job, rootp)
                    if st == "await_clip":
                        _set_status(job, "clip_dropped", now, note=f"drop {len(added)}")
                        st = "clip_dropped"

            # ⑵ PG-4 — drop 된 클립 중 아직 판정 없는 것
            if str(job.get("status") or "") == "clip_dropped":
                gate_policy = pol
                for drop in list(job.get("drops") or []):
                    if not isinstance(drop, dict) or _pg4_for(job, drop):
                        continue
                    src = _source_for_clip(job, int(drop.get("clip") or 0)) or {}
                    ref_path = ""
                    if src.get("upload"):
                        cand = rootp / jid / "source" / f"clip{int(drop.get('clip') or 0)}_1080.jpg"
                        reff = Path(str(src.get("upload")))
                        ref_path = str(cand if cand.is_file() else reff)
                    if not ref_path or not Path(ref_path).is_file():
                        ref_path = str(src.get("orig") or "")
                    rec = _run_post_gate(job, drop, ref_path, gate_fn, gate_policy, now)
                    job.setdefault("pg4", []).append(rec)
                    changed = True
                    if rec["verdict"] == "pass":
                        out["passed"] += 1
                        job["pg4_streak"] = 0
                    elif rec["verdict"] == "unavailable":
                        out["unavailable"] += 1
                        job["pg4_streak"] = int(job.get("pg4_streak") or 0) + 1
                    else:
                        out["failed"] += 1
                        job["pg4_streak"] = 0
                    if int(job.get("pg4_streak") or 0) >= 3 and not stopped_today:
                        queue["stop"] = {"date": now.date().isoformat(), "at": _iso(now),
                                         "reason": "pg4_unavailable_streak", "job_id": jid}
                        stopped_today = True
                        _notify("⚠️ [플로우 클립] POST-PG4 판정 불가 연속 3클립 — 그날 플로우 조달을 중단합니다(0원 대체).")
                expected = [int(s.get("clip") or 0) for s in (job.get("sources") or []) if isinstance(s, dict)]
                decided = _decided_all(job)
                if decided or deadline_passed:
                    outcome = _decide(job, expected)
                    _set_status(job, outcome, now, note=("deadline" if deadline_passed and not decided else ""))
                    _set_status(job, "assembling", now)
                    to_resume.append((jid, _clips_payload(job, now)))
                    changed = True
                    continue

            # ⑶ 최종선 초과 · 클립 0개 → expired (이후 늦은 클립은 terminal 이라 무시)
            cur = str(job.get("status") or "")
            if cur == "await_clip" and deadline_passed:
                _set_status(job, "expired", now, note="deadline_final_missed")
                out["expired"].append(jid)
                changed = True
                _notify(f"⏰ [플로우 클립] 최종선 초과 — {jid} 미도착 → 기존 0원으로 게시 · 늦은 클립은 무시합니다.")
            elif cur == "clip_dropped" and deadline_passed and not (job.get("drops") or []):
                _set_status(job, "expired", now, note="deadline_final_missed")
                out["expired"].append(jid)
                changed = True

        if changed:
            queue["updated_at"] = _iso(now)
            _prune(queue, now)
            if not dry_run:
                _save_queue_raw(db, queue)

    # ---------- 2단계: _LOCK 밖에서 resume(조립·검수·게시) — 잡당 1회(assembling 은 재처리 금지)
    results: list = []
    for jid, clips in to_resume:
        job_snapshot = None
        # resume_fn 에는 최신 잡 사본을 넘긴다(snapshot 포함)
        try:
            with _LOCK:
                q2 = load_queue(db, policy=pol)
                job_snapshot = copy.deepcopy(_find(q2.get("jobs") or [], jid))
            if job_snapshot is None:
                continue
            fn = resume_fn or _default_resume
            res = fn(db, job_snapshot, clips) or {}
        except Exception as error:  # noqa: BLE001 — 재조립 금지(멱등) · 결과만 기록
            res = {"ok": False, "status": "fallback_zero", "reason": f"{type(error).__name__}: {str(error)[:200]}"}
            out["errors"].append(f"resume {jid}: {res['reason']}")
        results.append((jid, res))

    if results:
        with _LOCK:
            queue = load_queue(db, policy=pol)
            jobs = queue.get("jobs") if isinstance(queue.get("jobs"), list) else []
            queue["jobs"] = jobs
            for jid, res in results:
                job = _find(jobs, jid)
                if job is None:
                    continue
                job["resume_attempts"] = int(job.get("resume_attempts") or 0) + 1
                job["result"] = {k: res.get(k) for k in ("ok", "status", "reason", "review_id", "video_id",
                                                          "title", "note", "duration", "flow_job_id")}
                ok = bool(res.get("ok"))
                final = "done" if ok and str(res.get("status") or "done") != "fallback_zero" else "fallback_zero"
                _set_status(job, final, now, note=str(res.get("reason") or res.get("note") or "")[:160])
                out["resumed"].append({"job_id": jid, "ok": ok, "status": final,
                                       "reason": str(res.get("reason") or "")[:160],
                                       "review_id": str(res.get("review_id") or "")})
                (out["done"] if final == "done" else []).append(jid)
            queue["updated_at"] = _iso(now)
            _prune(queue, now)
            if not dry_run:
                _save_queue_raw(db, queue)
    if not dry_run and (changed or results):
        try:
            cleanup_dirs(rootp, now, queue)
        except Exception:  # noqa: BLE001 — 정리 실패는 무해
            pass
    return out


# ---------------------------------------------------------------- 정리
def _prune(queue: dict, now) -> None:
    """terminal 잡 24시간 뒤 제거 · 최근 50잡만 유지."""
    now = _as_kst(now)
    jobs = queue.get("jobs") if isinstance(queue.get("jobs"), list) else []
    kept = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        st = str(job.get("status") or "")
        if st in TERMINAL_STATES:
            upd = _parse_dt(job.get("updated_at")) or _parse_dt(job.get("created_at"))
            if upd is not None and (now - upd) > timedelta(hours=DONE_TTL_HOURS):
                continue
        kept.append(job)
    if len(kept) > KEEP_JOBS:
        kept = kept[-KEEP_JOBS:]
    queue["jobs"] = kept


def cleanup_dirs(rootp: Path, now, queue: dict) -> list:
    """`state/flow_clips/<job_id>/` 7일 보관 후 정리 — terminal 잡의 오래된 폴더만(활성 잡 보호)."""
    now = _as_kst(now)
    removed = []
    active = {str(j.get("job_id") or "") for j in (queue.get("jobs") or [])
              if isinstance(j, dict) and str(j.get("status") or "") not in TERMINAL_STATES}
    rootp = Path(rootp)
    if not rootp.is_dir():
        return removed
    for d in rootp.iterdir():
        if not d.is_dir() or d.name in active:
            continue
        try:
            mtime = datetime.fromtimestamp(d.stat().st_mtime, tz=KST)
        except OSError:
            continue
        if (now - mtime) > timedelta(days=DIR_TTL_DAYS):
            for child in sorted(d.rglob("*"), reverse=True):
                try:
                    child.unlink() if child.is_file() else child.rmdir()
                except OSError:
                    pass
            try:
                d.rmdir()
                removed.append(d.name)
            except OSError:
                pass
    return removed


def credits(db, now=None) -> dict:
    """현재 큐 크레딧 요약(브리핑·로그용)."""
    return credits_summary(load_queue(db), now)

