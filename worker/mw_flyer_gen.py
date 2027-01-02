# -*- coding: utf-8 -*-
"""mw_flyer_gen.py — 여행 전단지 8건 '움직이는 영상' B1 하이브리드 대기표 등록 (flyer-gen-0635 · 2027-01-02).

설계 근거: specs/2027-01-02-구글플로우-움직이는영상-서버연결-최소스펙-v1.0.md §5 · §9 · §10
  · specs/2027-01-02-65분-전단지-8건-생성-최적화-최소스펙-v1.0.md (TASK-575 B1)
  · 뮤즈 TASK-579 조건부 합의 · 대표님 2027-01-02 16:52 KST 승인

하는 일 (06:35 · 슬롯 flyer-gen-0635 — **schedule_plan 등록은 아직 하지 않는다** · 01-03 전단지 데이는 현행 0원 유지)
  1) 06:30 `flyer-plan` 이 오늘 배정한 8건(flyer_items.assigned_on=오늘 · deliver_channel 있음)을 읽는다.
  2) 건마다 PG-1(주제·수요) → PG-2(공식 원본 ≥1080px) → PG-3(대본·제목·가격 실측) 확인.
  3) 후보 이미지 PRE(`mw_quality_gate.pre_img_gate` · 글자·로고·사람 클로즈업 → motion_only) →
     ai_video 인 이미지만 AI 클립 후보.
  4) **B1 배분(TASK-575)**: 제휴 수수료 추정 상위 2건 = 3클립(24초) · 나머지 6건 = 1클립 AI + 모션 2컷
     → 1080px JPG q82 ≤300KB 압축(mw_flow_clip.prepare) → `flow.queue` 등록(총 12클립 · 60크레딧).
  5) **FLOW_CLIP_ENABLED=0(기본) 이면 즉시 skipped(호출·DB·파일 0)** — 01-03 전단지 데이 현행 0원 그대로.
  6) 클립 도착: `mw_flow_clip.poll` → POST-PG4(pg4-v1 6종) → `clip_set_decision`
     (3클립형은 2개↑ 대체 → 그 건 0원 전환 + 루다 알림 · B1 6건의 계획 모션 2컷은 대체로 세지 않음)
     → `resume_flow_job` 이 조립(§6) → 허브 업로드 → `flyer_items.official_media_type='video'`·`media_path`
     → 기존 `mw_flyer_publish` 의 publish_threads_video 경로.
  7) 07:40 최종선까지 미도착 → `expired` → 기존 0원(카드·모션) 그대로 게시(중단 없음).

실적 표기: 풀영상 n/8 · 부분 대체 m/8(통과 컷 수 병기 · B1 6건은 처음부터 부분 대체) · 0원 k/8.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

from mw_core import KST, REPO_ROOT, STATE_DIR, lit, log

BI_TOP_N = 2                 # 제휴 수수료 추정 상위 2건
BI_TOP_CLIPS = 3             # 상위 2건 × 3클립 = 24초
BI_REST_CLIPS = 1            # 나머지 6건 × 1클립 AI
BI_REST_MOTION = 2           # + 0원 모션 2컷
BI_MAX_ITEMS = 8
AI_CLIP_SECONDS = 8.0
MOTION_CUT_SECONDS = 8.0
MIN_SOURCE_SIDE = 1080

# 제휴 수수료 추정 요율(쿠팡트래블 최저 3%부터 — 개별 요율 미확인 → 최소치로 보수 추정)
COMMISSION_RATE = {"coupang_travel": 0.03, "adpick": 0.03, "tripdotcom": 0.03, "traveloka": 0.03}
DEFAULT_COMMISSION_RATE = 0.03

FLYER_SCENE_IDXS = (0, 1, 2)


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


# ---------------------------------------------------------------- B1 배분(순수 함수)
def estimate_commission(item: dict) -> float:
    """제휴 수수료 추정액(원) — 단가 × 요율. 요율 미확인이면 보수 최저 3%."""
    item = item if isinstance(item, dict) else {}
    try:
        price = float(item.get("price") or 0)
    except (TypeError, ValueError):
        price = 0.0
    rate = float(COMMISSION_RATE.get(str(item.get("partner") or ""), DEFAULT_COMMISSION_RATE))
    return round(price * rate, 2)


def _alloc_sort_key(item: dict):
    """고단가 2건 선정 기준(TASK-575): 수수료 추정액 내림차순 → 적립 유효기간 짧은 순 → id."""
    return (-estimate_commission(item), str(item.get("valid_until") or "9999-12-31"), str(item.get("id") or ""))


def b1_allocation(items: list, *, top_n: int = BI_TOP_N) -> list:
    """B1 하이브리드 배분 — 상위 top_n건 3클립(모션 0컷) · 나머지 1클립 + 모션 2컷.

    반환 각 항목: {flyer_id, hub_slug, title, rank, tier("top"|"rest"), ai_clips, motion_cuts,
                  scene_idxs, credits_planned, commission_estimate}
    """
    rows = [r for r in (items or []) if isinstance(r, dict)]
    ranked = sorted(rows, key=_alloc_sort_key)
    out = []
    for rank, item in enumerate(ranked[:BI_MAX_ITEMS], 1):
        top = rank <= int(top_n)
        ai_clips = BI_TOP_CLIPS if top else BI_REST_CLIPS
        motion = 0 if top else BI_REST_MOTION
        out.append({
            "flyer_id": str(item.get("id") or ""), "hub_slug": str(item.get("hub_slug") or ""),
            "title": str(item.get("title") or "")[:80], "rank": rank,
            "tier": "top" if top else "rest", "ai_clips": ai_clips, "motion_cuts": motion,
            "scene_idxs": list(FLYER_SCENE_IDXS[:ai_clips + motion]),
            "credits_planned": ai_clips * 5,
            "commission_estimate": estimate_commission(item),
        })
    return out


def b1_totals(allocs: list) -> dict:
    allocs = [a for a in (allocs or []) if isinstance(a, dict)]
    clips = sum(int(a.get("ai_clips") or 0) for a in allocs)
    motion = sum(int(a.get("motion_cuts") or 0) for a in allocs)
    return {"items": len(allocs), "top": sum(1 for a in allocs if a.get("tier") == "top"),
            "rest": sum(1 for a in allocs if a.get("tier") == "rest"),
            "ai_clips": clips, "motion_cuts": motion, "credits": clips * 5}


# ---------------------------------------------------------------- PG-1~3 (최소 확인)
def pg_checks(item: dict, today: str | None = None) -> dict:
    """PG-1(주제·수요) · PG-2(공식 원본) · PG-3(대본·제목·가격 실측) 최소 확인 — 하나라도 실패면 그 건 0원 유지."""
    item = item if isinstance(item, dict) else {}
    day = str(today or datetime.now(KST).date().isoformat())[:10]
    reasons = []
    gr = item.get("gate_report") if isinstance(item.get("gate_report"), dict) else {}
    pg1 = bool(str(item.get("title") or "").strip()) and bool(str(item.get("tracking_url") or "").strip()) \
        and bool(str(item.get("source_url") or "").strip())
    if not pg1:
        reasons.append("pg1_missing_topic_or_link")
    if gr and gr.get("ok") is False:
        pg1 = False
        reasons.append("pg1_gate_report_blocked:" + str(gr.get("blocked_reason") or "")[:40])
    media_url = str(item.get("official_media_url") or "").strip()
    mtype = str(item.get("official_media_type") or "image")
    pg2 = (mtype == "image" and bool(media_url))
    if not pg2:
        reasons.append("pg2_official_image_missing" + ("" if mtype == "image" else f" (type={mtype})"))
    try:
        price = int(item.get("price") or 0)
    except (TypeError, ValueError):
        price = 0
    vu = str(item.get("valid_until") or "")[:10]
    pg3 = price > 0 and (bool(item.get("ongoing")) or (bool(vu) and vu >= day))
    if not pg3:
        reasons.append("pg3_price_or_validity")
    return {"pg1": bool(pg1), "pg2": bool(pg2), "pg3": bool(pg3),
            "ok": bool(pg1 and pg2 and pg3), "reasons": reasons,
            "price": price, "valid_until": vu, "checked_on": day}


# ---------------------------------------------------------------- 후보 이미지(공식 원본)
def _local_repo_root(repo_root=None) -> Path:
    return Path(str(repo_root)) if repo_root else Path(str(REPO_ROOT))


def candidate_images(item: dict, repo_root=None, state_dir=None, need: int = 3, download_fn=None) -> list:
    """공식 원본 이미지 후보 로컬 경로 — raw.gallery_urls(다수) 우선 · 없으면 official_media_url 1장.

    반환: [{"path","url","w","h","sha256"}...] — 긴 변 ≥1080px 만(원본 비율 유지 · 크롭 0).
    """
    from PIL import Image
    import hashlib

    item = item if isinstance(item, dict) else {}
    root = _local_repo_root(repo_root)
    st = Path(str(state_dir)) if state_dir else (Path(str(STATE_DIR)) / "flyer_media")
    fid = str(item.get("id") or "flyer")
    out_dir = st / "flow_src" / fid
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
    urls = []
    for key in ("gallery_urls", "official_images", "images"):
        val = raw.get(key)
        if isinstance(val, list):
            for u in val:
                if isinstance(u, str) and u.strip() and u.strip() not in urls:
                    urls.append(u.strip())
                elif isinstance(u, dict) and str(u.get("url") or "").strip() not in urls:
                    urls.append(str(u.get("url")).strip())
            if urls:
                break
    single = str(item.get("official_media_url") or "").strip()
    if single and single not in urls:
        urls.append(single)
    # 이미 로컬에 있는 공식 원본 사본(허브 자산) — 다운로드 전에 우선 확인
    local = []
    mp = str(item.get("media_path") or "").strip()
    if mp and str(item.get("official_media_type") or "image") == "image":
        cand = Path(mp) if Path(mp).is_absolute() else (root / mp)
        if cand.is_file():
            local.append({"path": str(cand), "url": single, "sha256": ""})
    picked = []
    for idx, url in enumerate(urls[:8], 1):
        if len(picked) >= int(need):
            break
        dst = out_dir / f"src_{idx}.jpg"
        try:
            if callable(download_fn):
                got = download_fn(url, dst) or {}
                path = str(got.get("path") or dst)
            else:
                if not dst.is_file() or dst.stat().st_size <= 0:
                    from mw_flyer_publish import _download
                    got = _download(url, dst) or {}
                    if not got.get("ok"):
                        continue
                path = str(dst)
            with Image.open(path) as im:
                w, h = im.size
            if max(int(w), int(h)) < MIN_SOURCE_SIDE:
                continue
            sha = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            picked.append({"path": path, "url": url, "w": int(w), "h": int(h), "sha256": sha})
        except Exception as error:  # noqa: BLE001 — 후보 1장 실패는 다음 후보로
            log("WARN", f"[전단지 영상] 후보 이미지 실패 {fid[:8]} #{idx}: {type(error).__name__}: {str(error)[:100]}")
            continue
    if not picked:
        picked = local[:int(need)]
    return picked[:int(need)]


def pick_ai_candidates(images: list, *, gate_fn=None, channel: str = "flyer") -> list:
    """PRE 판정 — ai_video 인 이미지만 AI 클립 후보(글자·사람 클로즈업·판정 불가 → motion_only 0원)."""
    out = []
    for img in images or []:
        if not isinstance(img, dict) or not str(img.get("path") or "").strip():
            continue
        try:
            if callable(gate_fn):
                res = gate_fn(str(img["path"]), channel=channel) or {}
            else:
                import mw_quality_gate as QG
                res = QG.pre_img_gate(str(img["path"]), channel=channel) or {}
        except Exception:  # noqa: BLE001 — PRE 오류 = fail-safe motion_only
            continue
        decision = str(res.get("decision") or ("ai_video" if gate_fn is None and res.get("skipped") else ""))
        if decision == "ai_video" and not res.get("skipped") is True:
            out.append({**img, "pre": {"decision": decision, "verdict": res.get("verdict") or "",
                                        "reason": str(res.get("reason") or "")[:120]}})
    return out


# ---------------------------------------------------------------- 오늘 배정 8건
def load_assigned(db, day: str) -> list:
    sql = ("select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
           "select id::text as id, hub_slug, title, partner, mall, price, valid_until::text as valid_until, "
           "ongoing, official_media_url, official_media_type, media_path, tracking_url, source_url, "
           "summary, body_facts, raw, gate_report, deliver_channel, assigned_on::text as assigned_on, status "
           "from public.flyer_items where assigned_on = " + lit(day) + "::date "
           "and coalesce(deliver_channel, '') <> '' and status in ('draft','ready','queued') "
           "order by valid_until asc nulls last, created_at asc limit " + str(BI_MAX_ITEMS) + ") x")
    return _rows(db, sql)


# ---------------------------------------------------------------- 06:35 배치 — B1 대기표 등록
def run_gen(db, *, now=None, repo_root=None, gate_fn=None, fetch_images=None, policy=None) -> dict:
    """flyer-gen-0635 — 오늘 배정 8건 B1 하이브리드 대기표 등록(`flow.queue` · 12클립 · 60크레딧).

    FLOW_CLIP_ENABLED=0 이면 즉시 skipped(호출·DB·파일 0) — 01-03 전단지 데이는 현행 0원.
    """
    import mw_flow_clip as FC

    now = _as_kst(now)
    today = now.date().isoformat()
    if not FC.enabled(policy):
        return {"status": "skipped", "note": "전단지 영상 생성 — FLOW_CLIP_ENABLED=0(OFF) · 현행 0원 유지",
                "link": "", "evidence": {"flow_clip_enabled": False, "date": today}}
    ev = {"date": today, "items": 0, "await_clip": 0, "zero_fallback": 0, "jobs": [], "skipped": [],
          "allocs": [], "credits": {}}
    try:
        items = load_assigned(db, today)
    except Exception as error:  # noqa: BLE001
        return {"status": "partial", "note": f"전단지 영상 생성 — 오늘 배정 조회 실패({type(error).__name__})",
                "link": "", "evidence": {**ev, "error": str(error)[:160], "failure_class": "transient"}}
    allocs = b1_allocation(items)
    ev["items"] = len(items)
    ev["allocs"] = allocs
    totals = b1_totals(allocs)
    deadlines = FC.flyer_deadlines(now)
    root = _local_repo_root(repo_root)
    for a in allocs:
        item = next((r for r in items if str(r.get("id") or "") == a["flyer_id"]), {})
        fid = a["flyer_id"]
        checks = pg_checks(item, today)
        if not checks["ok"]:
            ev["skipped"].append({"flyer_id": fid, "tier": a["tier"], "reason": ",".join(checks["reasons"])[:160]})
            ev["zero_fallback"] += 1
            continue
        need = int(a["ai_clips"])
        images = candidate_images(item, repo_root=root, need=need, download_fn=fetch_images)
        cands = pick_ai_candidates(images, gate_fn=gate_fn, channel="flyer")
        ai_n = min(need, len(cands))
        if ai_n <= 0:
            ev["skipped"].append({"flyer_id": fid, "tier": a["tier"], "reason": "no_ai_candidate(pre_motion)"})
            ev["zero_fallback"] += 1
            continue
        sources = [{"clip": n, "scene_idx": n - 1, "orig": cands[n - 1]["path"]} for n in range(1, ai_n + 1)]
        scene_idxs = list(range(ai_n))
        snapshot = {
            "flyer_id": fid, "hub_slug": a["hub_slug"], "allocation": a,
            "item": {k: item.get(k) for k in ("id", "hub_slug", "title", "partner", "price", "valid_until",
                                              "tracking_url", "source_url", "official_media_url",
                                              "official_media_type", "media_path", "summary", "body_facts",
                                              "deliver_channel", "account") if k in item},
            "candidates": [{"clip": n, "scene_idx": n - 1, "orig": cands[n - 1]["path"],
                            "sha256": cands[n - 1].get("sha256") or "", "pre": cands[n - 1].get("pre") or {}}
                           for n in range(1, ai_n + 1)],
            "checked": {"price": checks["price"], "valid_until": checks["valid_until"], "in_stock": True},
            "motion_cuts": int(a.get("motion_cuts") or 0),
        }
        prepared = FC.prepare(db, kind="flyer", channel="flyer",
                              target={"flyer_id": fid, "hub_slug": a["hub_slug"], "title": a["title"],
                                      "scene_idxs": scene_idxs, "publish_at": deadlines.get("publish_at") or "",
                                      "tier": a["tier"]},
                              sources=sources, prompts=FC.flow_prompts("flyer", scene_idxs),
                              snapshot=snapshot, deadline_generate=deadlines["deadline_generate"],
                              deadline_final=deadlines["deadline_final"], now=now, policy=policy)
        if not prepared.get("ok"):
            ev["skipped"].append({"flyer_id": fid, "tier": a["tier"], "reason": str(prepared.get("reason") or "prepare_failed")})
            ev["zero_fallback"] += 1
            continue
        ev["await_clip"] += 1
        ev["jobs"].append({"job_id": prepared.get("job_id"), "flyer_id": fid, "tier": a["tier"],
                           "clips": ai_n, "motion_cuts": int(a.get("motion_cuts") or 0),
                           "credits": ai_n * FC.CREDITS_PER_CLIP})
    ev["credits"] = {"planned": sum(int(j["credits"]) for j in ev["jobs"]), "clips": sum(int(j["clips"]) for j in ev["jobs"]),
                     "motion_cuts_planned": totals["motion_cuts"]}
    note = (f"전단지 영상 B1 — await_clip {ev['await_clip']}건({ev['credits']['clips']}클립·{ev['credits']['planned']}크레딧) · "
            f"0원 대체 {ev['zero_fallback']}건(계획 모션 {totals['motion_cuts']}컷) · 최종선 07:40")
    log("INFO", "[전단지 영상] " + note[:180])
    status = "done" if ev["await_clip"] > 0 else "skipped"
    return {"status": status, "note": note[:1500], "link": "", "evidence": ev}


# ---------------------------------------------------------------- 클립 도착 → 조립 · 허브 업로드
def _flyer_scene_texts(snapshot: dict) -> list:
    """전단지 영상 3컷 자막·낭독 문장 — 저장 대본이 있으면 그대로, 없으면 상품 사실에서 결정적으로 만든다."""
    snap = snapshot if isinstance(snapshot, dict) else {}
    script = snap.get("script") if isinstance(snap.get("script"), dict) else {}
    scenes = script.get("scenes") if isinstance(script.get("scenes"), list) else []
    if scenes:
        out = []
        for sc in scenes[:3]:
            sc = sc if isinstance(sc, dict) else {}
            sub = sc.get("sub") if isinstance(sc.get("sub"), list) else ([sc.get("text")] if sc.get("text") else [])
            out.append({"text": "\n".join(str(x) for x in sub if str(x).strip())[:120],
                        "tts": str(sc.get("tts") or " ".join(str(x) for x in sub) or "")[:200]})
        while len(out) < 3:
            out.append({"text": out[-1]["text"] if out else "", "tts": out[-1]["tts"] if out else ""})
        return out
    item = snap.get("item") if isinstance(snap.get("item"), dict) else {}
    title = str(item.get("title") or "").strip()
    price = item.get("price")
    summary = item.get("summary") if isinstance(item.get("summary"), list) else []
    s1 = str(summary[0]) if len(summary) > 0 else title[:28]
    s2 = str(summary[1]) if len(summary) > 1 else (f"{int(price):,}원" if price else title[:24])
    s3 = (f"{int(price):,}원 · 아래 링크에서 확인하세요" if price else "자세한 정보는 본문 링크에서 확인하세요")
    return [{"text": title[:30] + ("\n" + s1 if s1 else ""), "tts": f"{title}. {s1}"},
            {"text": s2, "tts": s2},
            {"text": s3, "tts": s3}]


def build_flyer_script(snapshot: dict, clips: list) -> dict:
    """flow 잡 snapshot + 클립 결과 → shorts_assembler 대본 JSON(3컷 · 클립 씬은 pass 만 · 나머지는 0원 모션)."""
    snap = snapshot if isinstance(snapshot, dict) else {}
    item = snap.get("item") if isinstance(snap.get("item"), dict) else {}
    alloc = snap.get("allocation") if isinstance(snap.get("allocation"), dict) else {}
    texts = _flyer_scene_texts(snap)
    cands = snap.get("candidates") if isinstance(snap.get("candidates"), list) else []
    clip_by_idx = {}
    for c in clips or []:
        if isinstance(c, dict) and str(c.get("gen_type") or "") == "ai" and str(c.get("path") or ""):
            clip_by_idx[int(c.get("scene_idx") if c.get("scene_idx") is not None else 0)] = str(c["path"])
    scenes = []
    for idx in range(3):
        sc = {"text": texts[idx]["text"], "tts": texts[idx]["tts"], "min_duration": 3.0,
              "duration": AI_CLIP_SECONDS}
        src = next((c for c in cands if int(c.get("scene_idx") if c.get("scene_idx") is not None else 0) == idx), None)
        if src and str(src.get("orig") or "").strip():
            sc["image"] = str(src["orig"])
        if idx in clip_by_idx:
            sc["clip"] = clip_by_idx[idx]
        scenes.append(sc)
    return {"title": str(item.get("title") or alloc.get("title") or "전단지 영상")[:80],
            "voice": "ko-KR-SunHiNeural", "rate": "-5%", "volume": "+0%", "accent": "#FFD400",
            "scenes": scenes}


def _video_rel(item: dict) -> str:
    from mw_flyer_card import official_rel
    probe = {**item, "official_media_type": "video"}
    return official_rel(str(item.get("hub_slug") or ""), probe)


def assemble_flyer_video(db, flow_job: dict, clips: list, *, repo_root=None, run_fn=None) -> dict:
    """클립 씬 조립 → 허브 mp4 저장·커밋 → flyer_items official_media_type='video'·media_path.

    run_fn(script_dict, out_path, workdir) 를 주입하면 실제 ffmpeg 대신 시험용으로 대체(자체점검).
    """
    import mw_flow_clip as FC

    snap = flow_job.get("snapshot") if isinstance(flow_job.get("snapshot"), dict) else {}
    item = snap.get("item") if isinstance(snap.get("item"), dict) else {}
    fid = str(snap.get("flyer_id") or flow_job.get("target", {}).get("flyer_id") or "")
    if not snap or not fid:
        return {"ok": False, "reason": "snapshot_missing"}
    script = build_flyer_script(snap, clips)
    root = _local_repo_root(repo_root)
    rel = _video_rel(item)
    dest = root / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    job_dir = FC.root_dir() / str(flow_job.get("job_id") or fid)
    out_dir = job_dir / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = out_dir / (Path(rel).stem + ".mp4")
    script_path = out_dir / "flyer_script.json"
    script_path.write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        if callable(run_fn):
            res = run_fn(script, out_mp4, out_dir) or {}
        else:
            cmd = [sys.executable, "-X", "utf8", str(Path(str(REPO_ROOT)) / "scripts" / "shorts_assembler.py"),
                   "--script", str(script_path), "--out", str(out_mp4), "--motion", "--fps", "24"]
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            run = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=420, env=env)
            res = {"ok": run.returncode == 0 and out_mp4.is_file(), "stderr": (run.stderr or "")[-400:]}
        if not res.get("ok") or not out_mp4.is_file():
            return {"ok": False, "reason": "assemble_failed: " + str(res.get("stderr") or res.get("reason") or "")[:200]}
        shutil.copyfile(out_mp4, dest)
        commit_sha = ""
        try:
            from mw_flyer_hub import commit_and_push
            cr = commit_and_push(root, [rel], "feat(hub): 제휴 전단지 AI 클립 영상 — " + str(item.get("title") or fid)[:60])
            if cr.get("ok"):
                commit_sha = str(cr.get("sha") or "")
            else:
                return {"ok": False, "reason": "hub_commit_failed: " + str(cr.get("error") or "")[:160]}
        except Exception as error:  # noqa: BLE001
            return {"ok": False, "reason": "hub_commit_error: " + type(error).__name__}
        try:
            import mw_flyer_store as STORE
            STORE.set_fields(db, fid, {"official_media_type": "video", "media_path": rel,
                                       "last_error": ""}, expect_statuses=("draft", "ready", "queued"))
        except Exception as error:  # noqa: BLE001
            log("WARN", f"[전단지 영상] flyer_items 갱신 실패 {fid[:8]}: {type(error).__name__}: {str(error)[:120]}")
        return {"ok": True, "status": "done", "media_path": rel, "commit": commit_sha, "video_path": str(out_mp4),
                "note": "전단지 클립 영상 조립·허브 업로드 완료"}
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": f"assemble_error: {type(error).__name__}: {str(error)[:160]}"}


def resume_flow_job(db, flow_job: dict, clips: list | None = None) -> dict:
    """mw_flow_clip.poll → 전단지 잡 1건: 클립 있으면 조립·허브 업로드 · 0개면 0원 폴백(기존 카드 경로 유지)."""
    flow_job = flow_job if isinstance(flow_job, dict) else {}
    snap = flow_job.get("snapshot") if isinstance(flow_job.get("snapshot"), dict) else {}
    if str(flow_job.get("kind") or "") != "flyer" or not snap:
        return {"ok": False, "status": "fallback_zero", "reason": "snapshot_missing"}
    use = [c for c in (clips if clips is not None else flow_job.get("clip_results") or [])
           if isinstance(c, dict) and str(c.get("gen_type") or "") == "ai" and str(c.get("path") or "")]
    if not use:
        return {"ok": False, "status": "fallback_zero", "reason": "zero_ai_clips",
                "note": "AI 클립 0개 — 기존 0원(카드·모션) 그대로"}
    res = assemble_flyer_video(db, flow_job, use)
    return {"ok": bool(res.get("ok")), "status": "done" if res.get("ok") else "fallback_zero",
            "reason": str(res.get("reason") or ""), "media_path": str(res.get("media_path") or ""),
            "note": str(res.get("note") or "")}


def handle_flyer_gen(ctx: dict) -> dict:
    """flyer-gen-0635 핸들러 진입점 (mw_routine_handlers 등록은 아직 하지 않는다 — 파일럿·확대 재판정 뒤)."""
    return run_gen(ctx["db"], now=ctx.get("now"))

