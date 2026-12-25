# -*- coding: utf-8 -*-
"""scripts/longform_compiler.py — 눈깜빡 롱폼 자동 컴필레이션 (2026-12-25 NY-B)

- 날짜 하드코딩 없음: 호출 시(매일 `longform-nyun-daily` 점검) 대상 쇼츠의 누적 길이를 자동 합산해
  **≥ 480초(8분)** 이면 롱폼 1편을 만든다(임계·조건은 mw_channel_config 눈깜빡 longform 블록 · env NYUN_LONGFORM_MIN_SECONDS).
- 편입 자격: 눈깜빡 · 쇼츠(format='shorts') · 승인(approved) · 업로드 완료(uploaded·video id 있음) ·
  YouTube 조회수 1,000회 이상 · 길이 15초 이상 · 이전 롱폼 미사용 · chart_type 있는 클립만 ·
  도표 종류는 1바퀴 우선 + 종류당 최대 2편(2바퀴째는 1바퀴째와 다른 영상 · 연속 금지 · 2026-12-25 v1.2).
- 원본 승인 MP4 재조립(A안 · ffmpeg · 비용 0원): 가운데 9:16 원본(608×1080 · 크롭·왜곡 없음) + 좌우 블러 배경 + Pillow 패널.
- 재사용/비진정성 정책 방어(2026-12-24 마크 필수 조건): 클립마다 타이틀 카드 + 새 TTS 한 문장, 클립 1회용(used_video_ids),
  챕터(00:00 시작 · 3개 이상 · 각 10초 이상), 전용 썸네일 1280×720, 저빈도(하루 1회 점검 · 도달 시에만 1편).
- 결과: 02_review/<uuid>.mp4 + .jpg → Storage → mp4_reviews(pending · format='longform') + mp4-wait 대기 슬롯
  → 대표님 #mp4 승인 → 기존 업로드 파이프라인(롱폼 분기: /watch 주소 · #shorts 없음 · 챕터 설명란).

연결: worker/mw_routine_handlers.py handle_compile · worker/mw_channel_config.py nyun_longform_conf
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
_WORKER = str(REPO_ROOT / "worker")
if _WORKER not in sys.path:
    sys.path.insert(0, _WORKER)

from mw_core import KST, lit, log  # noqa: E402
from mw_channel_config import CHANNEL_CONFIG, nyun_longform_conf  # noqa: E402

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except Exception:  # pragma: no cover
    Image = ImageDraw = ImageFont = ImageOps = None

CHANNEL = "nyunkkambbak"
ACCENT = (245, 180, 0)          # #F5B400 — 눈깜빡 강조색(mw_channel_config accent)
BG_TOP = (14, 24, 42)
BG_BOTTOM = (4, 8, 16)
VIDEO_ROOT = Path(os.environ.get("LAB_VIDEO_ROOT") or r"D:\LabStudio\videos")
REVIEW_DIR = VIDEO_ROOT / "02_review"
AUDIO_ROOT = Path(os.environ.get("LAB_AUDIO_ROOT") or r"D:\LabStudio\audio")
FONT_CANDIDATES = (
    r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\malgunbd.ttf", r"C:\Windows\Fonts\malgun.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Bold.otf",
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
)


# ---------------------------------------------------------------- 공통
def _rows(db, sql: str) -> list:
    data = db.q(sql)
    if isinstance(data, list) and data:
        value = data[0].get("rows")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
        return value or []
    return data if isinstance(data, list) else []


def _tool(name: str) -> str:
    p = shutil.which(name)
    if not p:
        raise RuntimeError(f"'{name}' 를 찾을 수 없습니다(PATH 확인)")
    return p


def _run(cmd: list, what: str) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"{what} 실패: " + ((proc.stderr or proc.stdout or "")[-600:]))


def _ffprobe_duration(path) -> float:
    proc = subprocess.run([_tool("ffprobe"), "-v", "error", "-show_entries", "format=duration",
                           "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True)
    try:
        return float((proc.stdout or "").strip() or 0)
    except ValueError:
        return 0.0


def _ffprobe_info(path) -> dict:
    """영상 스트림 폭·높이·fps·오디오 유무."""
    proc = subprocess.run([_tool("ffprobe"), "-v", "error", "-show_entries",
                           "stream=codec_type,width,height,r_frame_rate", "-of", "json", str(path)],
                          capture_output=True, text=True)
    info = {"width": 0, "height": 0, "fps": 0.0, "has_audio": False, "has_video": False}
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        return info
    for st in data.get("streams") or []:
        if st.get("codec_type") == "video" and not info["has_video"]:
            info["has_video"] = True
            info["width"] = int(st.get("width") or 0)
            info["height"] = int(st.get("height") or 0)
            rate = str(st.get("r_frame_rate") or "0/1")
            try:
                a, b = rate.split("/")
                info["fps"] = round(float(a) / max(float(b), 1.0), 2)
            except Exception:  # noqa: BLE001
                info["fps"] = 0.0
        if st.get("codec_type") == "audio":
            info["has_audio"] = True
    return info


def fmt_ts(seconds: float) -> str:
    s = int(round(max(0.0, float(seconds or 0))))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"


def chart_name(chart_type: str, conf: dict | None = None) -> str:
    c = conf or nyun_longform_conf()
    names = c.get("chart_names") or {}
    name = str(names.get(str(chart_type or "").strip(), "") or "").strip()
    return name or "Optical Illusion"


def clip_set_hash(video_ids) -> str:
    """이미 합쳐진 영상 ID 집합 해시 — 같은 집합 재컴파일(중복 생성) 방지."""
    ids = sorted(str(v).strip() for v in (video_ids or []) if str(v).strip())
    return hashlib.sha1(",".join(ids).encode("utf-8")).hexdigest()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 자격 조회
def select_candidates(db) -> list:
    """눈깜빡 쇼츠 후보 — 승인 · 업로드 완료 · video id 있음(조회수는 호출부가 YouTube API 로 넘긴다)."""
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           " select id::text as id, channel, coalesce(format,'shorts') as format, title, "
           "  coalesce(duration_sec, 0) as duration_sec, "
           "  coalesce(meta->>'chart_type','') as chart_type, coalesce(file_path,'') as file_path, "
           "  coalesce(upload_video_id,'') as upload_video_id, coalesce(upload_url,'') as upload_url, "
           "  coalesce(uploaded_at::text,'') as uploaded_at, coalesce(meta,'{}'::jsonb) as meta "
           " from public.mp4_reviews "
           " where channel = 'nyunkkambbak' and coalesce(format,'shorts') = 'shorts' "
           "   and status = 'approved' and upload_status = 'uploaded' "
           "   and coalesce(upload_video_id,'') <> '' "
           " order by uploaded_at asc nulls last) t")
    out = []
    for r in _rows(db, sql):
        row = dict(r or {})
        row["duration_sec"] = float(row.get("duration_sec") or 0)
        m = row.get("meta")
        if isinstance(m, str):
            try:
                row["meta"] = json.loads(m)
            except ValueError:
                row["meta"] = {}
        out.append(row)
    return out


def previous_longforms(db) -> list:
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           " select id::text as id, status, coalesce(upload_status,'') as upload_status, "
           "  coalesce(meta,'{}'::jsonb) as meta from public.mp4_reviews "
           " where channel = 'nyunkkambbak' and coalesce(format,'shorts') = 'longform') t")
    out = []
    for r in _rows(db, sql):
        row = dict(r or {})
        m = row.get("meta")
        if isinstance(m, str):
            try:
                row["meta"] = json.loads(m)
            except ValueError:
                row["meta"] = {}
        out.append(row)
    return out


def used_video_ids(db) -> set:
    """이전 롱폼(폐기 제외)이 이미 합친 쇼츠 video id — 클립 1회용(재사용 금지)."""
    used = set()
    for row in previous_longforms(db):
        if str(row.get("status") or "") == "discarded":
            continue
        m = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        for vid in (m.get("used_video_ids") or []):
            if str(vid).strip():
                used.add(str(vid).strip())
        for clip in (m.get("clips") or []):
            if isinstance(clip, dict) and str(clip.get("video_id") or "").strip():
                used.add(str(clip["video_id"]).strip())
    return used


def prev_clip_hashes(db) -> set:
    out = set()
    for row in previous_longforms(db):
        if str(row.get("status") or "") == "discarded":
            continue
        m = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        h = str(m.get("clip_set_hash") or "").strip()
        if h:
            out.add(h)
    return out


def has_open_longform(db) -> dict | None:
    """아직 결재·업로드 전인 롱폼(대기·승인·보류) — 있으면 동시 1편 원칙으로 새로 만들지 않는다."""
    sql = ("select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
           " select id::text as id, status from public.mp4_reviews "
           " where channel = 'nyunkkambbak' and coalesce(format,'shorts') = 'longform' "
           "   and status in ('pending','hold','approved') and coalesce(upload_status,'') = '' "
           " order by updated_at asc limit 1) t")
    rows = _rows(db, sql)
    return rows[0] if rows else None


def next_volume(db) -> int:
    vol = 0
    for row in previous_longforms(db):
        if str(row.get("status") or "") == "discarded":
            continue
        m = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        try:
            vol = max(vol, int(m.get("volume") or 0))
        except (TypeError, ValueError):
            continue
    return vol + 1


# ---------------------------------------------------------------- 편성(누적 길이 ≥ 480초 자동 감지)
def plan_volume(candidates, views: dict, used: set, conf: dict | None = None) -> dict:
    """후보 → 편입 자격 필터 → 조회수 내림차순으로 누적 길이 ≥ 480초가 될 때까지 편성.
    도표 종류(chart_type)는 1바퀴 우선 + 종류당 최대 2편(2바퀴째는 다른 영상) · 빈 chart_type 제외(v1.2)."""
    c = conf or nyun_longform_conf()
    threshold = float(c.get("min_clip_seconds") or 480)
    min_views = int(c.get("min_views") or 1000)
    clip_min = float(c.get("clip_min_sec") or 15)
    max_clips = int(c.get("max_clips") or 30)
    used_set = {str(v).strip() for v in (used or set()) if str(v).strip()}
    ex_short = ex_used = ex_low = ex_nochart = ex_cap = 0
    elig = []
    for r in (candidates or []):
        row = dict(r or {})
        vid = str(row.get("upload_video_id") or "").strip()
        dur = float(row.get("duration_sec") or 0)
        vw = int((views or {}).get(vid, row.get("views") or 0) or 0)
        if not vid or dur < clip_min:
            ex_short += 1
            continue
        if vid in used_set:
            ex_used += 1
            continue
        if vw < min_views:
            ex_low += 1
            continue
        if not str(row.get("chart_type") or "").strip():
            ex_nochart += 1         # 2026-12-25 v1.2(뮤즈 필수 보완 3): 도표 종류를 모르는 클립은 편입하지 않는다
            continue
        row["views"] = vw
        elig.append(row)
    elig.sort(key=lambda r: (-int(r.get("views") or 0), str(r.get("uploaded_at") or ""), str(r.get("id") or "")))
    # 도표 종류: 1바퀴(서로 다른 chart_type) 우선 → 14종을 다 쓰고도 480초가 안 되면 그때만 2바퀴째(연속 같은 종류 금지).
    #   실측: 활성 도표 14종 × 25~30초 = 최대 378초 < 480초 → '중복 0'만으로는 480초에 도달할 수 없다.
    primary, extra, seen_chart, first_src, chart_count = [], [], set(), {}, {}
    for row in elig:
        ct = str(row.get("chart_type") or "").strip()
        if ct and ct in seen_chart:
            # 2026-12-25 NY v1.1(마크 1차 보완): 2바퀴째는 1바퀴째와 **다른 영상**(별개 업로드)만 —
            #   같은 영상 재사용 금지 · 새 TTS·타이틀 카드·챕터와 함께 비진정성(재사용) 방어.
            # 2026-12-25 v1.2(뮤즈 TASK-206 필수 보완 3): 같은 chart_type 은 **최대 2편**까지만(3번째부터 제외).
            if int(chart_count.get(ct) or 0) >= 2:
                ex_cap += 1
                continue
            base_vid, base_up = first_src.get(ct) or ("", "")
            up = str(row.get("uploaded_at") or "")
            if str(row.get("upload_video_id") or "") == base_vid:
                ex_cap += 1
                continue
            if up and base_up and up == base_up:
                ex_cap += 1
                continue
            chart_count[ct] = 2
            extra.append(row)
        else:
            if ct:
                seen_chart.add(ct)
                chart_count[ct] = 1
                first_src[ct] = (str(row.get("upload_video_id") or ""), str(row.get("uploaded_at") or ""))
            primary.append(row)
    pending = primary + extra
    picked, total, last_ct = [], 0.0, ""
    while pending and len(picked) < max_clips and total < threshold:
        idx = next((i for i, r in enumerate(pending)
                    if str(r.get("chart_type") or "").strip() != last_ct), 0)
        row = pending.pop(idx)
        picked.append(row)
        total += float(row.get("duration_sec") or 0)
        last_ct = str(row.get("chart_type") or "").strip()
    reached = total >= threshold
    round2 = sum(1 for r in picked if str(r.get("chart_type") or "").strip() not in dict(
        (str(x.get("chart_type") or "").strip(), i) for i, x in enumerate(primary)).keys() or
        str(r.get("upload_video_id")) not in {str(x.get("upload_video_id")) for x in primary})
    return {
        "reached": reached,
        "threshold": threshold,
        "clip_sum_sec": round(total, 2),
        "eligible": len(elig),
        "picked": picked,
        "clip_set_hash": clip_set_hash([p.get("upload_video_id") for p in picked]),
        "excluded": {"short": ex_short, "used": ex_used, "low_views": ex_low,
                     "no_chart": ex_nochart, "chart_cap": ex_cap},
        "chart_types": len({str(p.get("chart_type") or "") for p in picked if str(p.get("chart_type") or "")}),
        "chart_rounds": {"round1": sum(1 for r in picked if r.get("upload_video_id") in
                                       {str(x.get("upload_video_id")) for x in primary}),
                         "round2": round2},
    }


def projected_seconds(picked, conf: dict | None = None, card_lengths: list | None = None) -> float:
    c = conf or nyun_longform_conf()
    card = float(c.get("title_card_sec") or 3.0)
    intro = float(c.get("intro_sec") or 12.0)
    outro = float(c.get("outro_sec") or 12.0)
    total = intro + outro
    for i, p in enumerate(picked or []):
        cl = float(card_lengths[i]) if card_lengths and i < len(card_lengths) else card
        total += cl + float(p.get("duration_sec") or 0)
    return round(total, 2)


def build_chapters(picked, conf: dict | None = None, intro_sec: float | None = None,
                   card_lengths: list | None = None) -> list:
    """YouTube 챕터 — 00:00 시작 · 3개 이상 · 각 10초 이상(인트로/아웃트로 12초 · 클립 챕터 ≥ 18초)."""
    c = conf or nyun_longform_conf()
    card = float(c.get("title_card_sec") or 3.0)
    t = float(intro_sec if intro_sec is not None else (c.get("intro_sec") or 12.0))
    lines = ["00:00 Intro"]
    for i, p in enumerate(picked or [], 1):
        lines.append(f"{fmt_ts(t)} Illusion {i} — {chart_name(p.get('chart_type'), c)}")
        cl = float(card_lengths[i - 1]) if card_lengths and i - 1 < len(card_lengths) else card
        t += cl + float(p.get("duration_sec") or 0)
    lines.append(f"{fmt_ts(t)} Outro")
    return lines


def _ts_to_seconds(ts: str) -> int:
    parts = [int(x) for x in str(ts or "0").split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0] if parts else 0


def chapter_problems(chapters: list) -> list:
    """챕터 규칙 위반 목록 — 첫 00:00 · 3개 이상 · 오름차순 · 각 10초 이상."""
    problems = []
    lines = [str(x).strip() for x in (chapters or []) if str(x).strip()]
    if len(lines) < 3:
        problems.append(f"챕터 3개 미만({len(lines)})")
        return problems
    secs = []
    for ln in lines:
        head = ln.split(" ", 1)[0]
        if ":" not in head:
            problems.append("챕터 타임스탬프 아님: " + ln[:40])
            continue
        secs.append(_ts_to_seconds(head))
    if not secs or secs[0] != 0:
        problems.append("첫 챕터가 00:00 이 아님")
    if any(b <= a for a, b in zip(secs, secs[1:])):
        problems.append("챕터 시각이 오름차순이 아님")
    for i in range(len(secs)):
        nxt = secs[i + 1] if i + 1 < len(secs) else None
        if nxt is not None and nxt - secs[i] < 10:
            problems.append(f"챕터 {i + 1} 길이 10초 미만({nxt - secs[i]}초)")
    return problems


def build_title(volume: int, n_clips: int, conf: dict | None = None) -> str:
    c = conf or nyun_longform_conf()
    tpl = str(c.get("title_template") or "{n} Optical Illusions That Fool Your Brain — Stare 15 Seconds Each (Vol. {vol})")
    return tpl.format(n=int(n_clips), vol=int(volume))[:100]


def build_description(title: str, clips: list, chapters: list, conf: dict | None = None) -> str:
    c = conf or nyun_longform_conf()
    lines = [title, "", str(c.get("desc_intro") or "").format(n=len(clips or [])), ""]
    lines += list(chapters or [])
    lines += ["", str(c.get("desc_outro") or ""), "", str(c.get("ai_notice") or ""),
              " ".join(c.get("hashtags") or [])]
    return "\n".join(lines)[:5000]


# ---------------------------------------------------------------- Pillow 카드
def _font_path() -> str:
    explicit = str(os.environ.get("LAB_YT_FONT") or "").strip()
    if explicit and Path(explicit).exists():
        return explicit
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return path
    raise RuntimeError("폰트를 찾지 못했습니다 — LAB_YT_FONT 로 ttf/otf 경로를 지정하세요")


def _font(size: int):
    return ImageFont.truetype(_font_path(), int(size))


def _gradient(w: int, h: int):
    img = Image.new("RGB", (w, h), BG_BOTTOM)
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=(int(BG_TOP[0] + (BG_BOTTOM[0] - BG_TOP[0]) * t),
                                       int(BG_TOP[1] + (BG_BOTTOM[1] - BG_TOP[1]) * t),
                                       int(BG_TOP[2] + (BG_BOTTOM[2] - BG_TOP[2]) * t)))
    return img


def _wrap(draw, text: str, font, max_w: int) -> list:
    words, lines, cur = str(text or "").split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=font) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _ctext(draw, cx, y, text, font, fill=(255, 255, 255), anchor="ma"):
    draw.text((cx, y), text, font=font, fill=fill, anchor=anchor)


def make_intro_card(conf: dict, n_clips: int):
    w, h = int(conf.get("width") or 1920), int(conf.get("height") or 1080)
    img = _gradient(w, h)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, 10], fill=ACCENT)
    _ctext(d, w // 2, 150, "BLINK LAB  ·  OPTICAL ILLUSION TEST", _font(40), ACCENT)
    _ctext(d, w // 2, 300, f"{int(n_clips)} OPTICAL ILLUSIONS", _font(132), (255, 255, 255))
    _ctext(d, w // 2, 480, "THAT FOOL YOUR BRAIN", _font(84), ACCENT)
    d.line([(w // 2 - 220, 620), (w // 2 + 220, 620)], fill=ACCENT, width=6)
    _ctext(d, w // 2, 680, "Stare at each one for 15 seconds", _font(58), (235, 240, 248))
    _ctext(d, w // 2, 820, "Can your eyes be fooled?", _font(46), (170, 185, 205))
    return img


def make_title_card(conf: dict, index: int, n_clips: int, name: str):
    w, h = int(conf.get("width") or 1920), int(conf.get("height") or 1080)
    img = _gradient(w, h)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, 10], fill=ACCENT)
    _ctext(d, w // 2, 230, f"ILLUSION {int(index):02d} / {int(n_clips):02d}", _font(56), ACCENT)
    font = _font(104)
    while draw_width(d, name, font) > w - 240 and font.size > 56:
        font = _font(font.size - 6)
    _ctext(d, w // 2, 420, name, font, (255, 255, 255))
    d.line([(w // 2 - 180, 600), (w // 2 + 180, 600)], fill=ACCENT, width=5)
    _ctext(d, w // 2, 680, "STARE AT THE CENTER DOT  ·  15 SECONDS", _font(48), (225, 232, 244))
    _ctext(d, w // 2, 880, "BLINK LAB", _font(38), ACCENT)
    return img


def make_outro_card(conf: dict):
    w, h = int(conf.get("width") or 1920), int(conf.get("height") or 1080)
    img = _gradient(w, h)
    d = ImageDraw.Draw(img)
    d.rectangle([0, h - 10, w, h], fill=ACCENT)
    _ctext(d, w // 2, 220, "DID YOUR EYES FOOL YOU?", _font(112), (255, 255, 255))
    _ctext(d, w // 2, 430, "Tell us in the comments", _font(68), ACCENT)
    _ctext(d, w // 2, 590, "Subscribe for a new illusion every day", _font(58), (230, 238, 248))
    d.line([(w // 2 - 180, 740), (w // 2 + 180, 740)], fill=ACCENT, width=5)
    _ctext(d, w // 2, 820, "BLINK LAB", _font(44), ACCENT)
    return img


def draw_width(draw, text: str, font) -> float:
    return draw.textlength(str(text or ""), font=font)


def make_overlay(conf: dict, index: int, n_clips: int, name: str):
    """클립 위 투명 패널 — 좌: ILLUSION n/n + 이름 · 우: 응시 안내. 가운데 608px 원본은 가리지 않는다."""
    w, h = int(conf.get("width") or 1920), int(conf.get("height") or 1080)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    fg_x0, fg_x1 = (w - 608) // 2, (w + 608) // 2
    d.rectangle([fg_x0 - 4, 0, fg_x0, h], fill=ACCENT + (255,))
    d.rectangle([fg_x1, 0, fg_x1 + 4, h], fill=ACCENT + (255,))
    left_cx = fg_x0 // 2
    right_cx = fg_x1 + (w - fg_x1) // 2
    _ctext(d, left_cx, 420, f"ILLUSION {int(index):02d} / {int(n_clips):02d}", _font(40), ACCENT + (255,))
    f = _font(52)
    lines = _wrap(d, name, f, fg_x0 - 90)
    y = 500
    for ln in lines:
        _ctext(d, left_cx, y, ln, f, (255, 255, 255, 255))
        y += 64
    _ctext(d, left_cx, 900, "BLINK LAB", _font(30), (200, 210, 225, 255))
    _ctext(d, right_cx, 360, "STARE AT THE CENTER DOT", _font(38), (255, 255, 255, 255))
    _ctext(d, right_cx, 430, "15s", _font(120), ACCENT + (255,))
    _ctext(d, right_cx, 640, "What did you see?", _font(44), (255, 255, 255, 255))
    _ctext(d, right_cx, 710, "Comment below", _font(44), ACCENT + (255,))
    return img


def make_thumbnail(conf: dict, frames: list, n_clips: int, duration_sec: float):
    """전용 썸네일 1280×720 — 상위 3편 프레임 3분할 + 큰 문구 + BLINK LAB."""
    w, h = 1280, 720
    img = Image.new("RGB", (w, h), BG_BOTTOM)
    panel = w // 3
    for i, fp in enumerate(list(frames or [])[:3]):
        try:
            src = Image.open(fp).convert("RGB")
            fit = ImageOps.fit(src, (panel, h), centering=(0.5, 0.5))
            img.paste(fit, (i * panel, 0))
        except Exception:  # noqa: BLE001
            continue
    veil = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    vd = ImageDraw.Draw(veil)
    vd.rectangle([0, 0, w, 210], fill=(4, 8, 16, 205))
    vd.rectangle([0, h - 96, w, h], fill=(4, 8, 16, 220))
    img = Image.alpha_composite(img.convert("RGBA"), veil).convert("RGB")
    d = ImageDraw.Draw(img)
    mins = max(1, int(round(float(duration_sec or 0) / 60.0)))
    _ctext(d, w // 2, 34, f"{int(n_clips)} ILLUSIONS IN {mins} MINUTE" + ("S" if mins != 1 else ""), _font(76), (255, 255, 255))
    _ctext(d, w // 2, 140, "STARE 15 SECONDS EACH", _font(40), ACCENT)
    _ctext(d, w // 2, h - 78, "BLINK LAB", _font(44), ACCENT)
    d.rectangle([0, h - 6, w, h], fill=ACCENT)
    return img


# ---------------------------------------------------------------- TTS · BGM
async def _tts_async(text: str, voice: str, rate: str, out: Path) -> None:
    import edge_tts
    com = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await com.save(str(out))


def synth_tts(text: str, voice: str, rate: str, out: Path, tries: int = 3) -> float:
    """edge-tts 합성(3회 재시도) → 길이(초) 반환."""
    last = None
    for i in range(tries):
        try:
            asyncio.run(_tts_async(text, voice, rate, out))
            if out.exists() and out.stat().st_size > 800:
                return _ffprobe_duration(out)
            last = RuntimeError("빈 오디오")
        except Exception as error:  # noqa: BLE001
            last = error
            time.sleep(1.5 * (i + 1))
    raise RuntimeError("음성 합성 실패: " + str(last)[:160])


def pick_bgm(conf: dict) -> str | None:
    if (os.environ.get("LAB_A1_BGM") or "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    folder = AUDIO_ROOT / str(conf.get("bgm") or "")
    try:
        files = sorted(p for p in folder.glob("*.mp3") if p.is_file())
    except OSError:
        return None
    return str(files[0]) if files else None


# ---------------------------------------------------------------- ffmpeg 세그먼트
def _enc_args(conf: dict) -> list:
    fps = int(conf.get("fps") or 30)
    return ["-r", str(fps), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-profile:v", "main", "-level", "4.0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]


def make_card_segment(card_path: Path, tts_path: Path, dur: float, out: Path, conf: dict,
                      bgm: str | None = None, bgm_volume: float = 0.10) -> None:
    """정지 카드 + TTS(+BGM 베드) → 세그먼트 mp4(카드 길이 dur초 고정)."""
    ff = _tool("ffmpeg")
    fps = int(conf.get("fps") or 30)
    w, h = int(conf.get("width") or 1920), int(conf.get("height") or 1080)
    if bgm and Path(bgm).exists():
        flt = (f"[1:a]aresample=48000,apad=whole_dur={dur:.3f}[va];"
               f"[2:a]aresample=48000,volume={bgm_volume:.3f},atrim=0:{dur:.3f}[bg];"
               f"[va][bg]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
        cmd = [ff, "-y", "-v", "error", "-loop", "1", "-framerate", str(fps), "-t", f"{dur:.3f}", "-i", str(card_path),
               "-i", str(tts_path), "-stream_loop", "-1", "-i", bgm,
               "-filter_complex", flt, "-map", "0:v", "-map", "[a]",
               "-vf", f"scale={w}:{h},fps={fps},format=yuv420p", *_enc_args(conf), "-t", f"{dur:.3f}", str(out)]
    else:
        flt = f"[1:a]aresample=48000,apad=whole_dur={dur:.3f}[a]"
        cmd = [ff, "-y", "-v", "error", "-loop", "1", "-framerate", str(fps), "-t", f"{dur:.3f}", "-i", str(card_path),
               "-i", str(tts_path), "-filter_complex", flt, "-map", "0:v", "-map", "[a]",
               "-vf", f"scale={w}:{h},fps={fps},format=yuv420p", *_enc_args(conf), "-t", f"{dur:.3f}", str(out)]
    _run(cmd, "롱폼 카드 세그먼트")


def make_clip_segment(clip: Path, overlay: Path, dur: float, out: Path, conf: dict) -> None:
    """9:16 원본 → 1920×1080: 가운데 608×1080 원본(무크롭) + 좌우 블러 배경 + 오버레이 패널."""
    ff = _tool("ffmpeg")
    w, h = int(conf.get("width") or 1920), int(conf.get("height") or 1080)
    fps = int(conf.get("fps") or 30)
    fade_out = max(0.0, dur - 0.25)
    flt = (f"[0:v]split=2[bgs][fgs];"
           f"[bgs]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=24:2,"
           f"eq=brightness=-0.22:saturation=0.85[bg];"
           f"[fgs]scale=-2:{h}:flags=lanczos[fg];"
           f"[bg][fg]overlay=x=(W-w)/2:y=0[ov];"
           f"[ov][1:v]overlay=0:0,format=yuv420p,fps={fps}[v];"
           f"[0:a]aresample=48000,afade=t=in:st=0:d=0.25,afade=t=out:st={fade_out:.3f}:d=0.25[a]")
    cmd = [ff, "-y", "-v", "error", "-i", str(clip), "-loop", "1", "-i", str(overlay),
           "-filter_complex", flt, "-map", "[v]", "-map", "[a]", *_enc_args(conf), "-t", f"{dur:.3f}", str(out)]
    _run(cmd, "롱폼 클립 세그먼트")


def concat_and_normalize(segments: list, out: Path, work: Path, conf: dict) -> None:
    ff = _tool("ffmpeg")
    lst = work / "segments.txt"
    lst.write_text("".join(f"file '{Path(s).as_posix()}'\n" for s in segments), encoding="utf-8")
    merged = work / "merged.mp4"
    _run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(merged)],
         "롱폼 세그먼트 합치기")
    lufs = float(conf.get("lufs") or -14)
    _run([ff, "-y", "-v", "error", "-i", str(merged), "-c:v", "copy",
          "-af", f"loudnorm=I={lufs:.1f}:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
          "-movflags", "+faststart", str(out)], "롱폼 음량 평준화·마무리")


def extract_frame(clip: Path, at: float, out: Path) -> bool:
    ff = _tool("ffmpeg")
    proc = subprocess.run([ff, "-y", "-v", "error", "-ss", f"{max(0.0, at):.2f}", "-i", str(clip),
                           "-frames:v", "1", "-q:v", "2", str(out)], capture_output=True, text=True)
    return proc.returncode == 0 and out.exists() and out.stat().st_size > 1000


# ---------------------------------------------------------------- 결과 자체점검
def render_selfcheck(out_mp4: Path, chapters: list, picked: list, conf: dict) -> dict:
    problems = []
    dur = _ffprobe_duration(out_mp4)
    info = _ffprobe_info(out_mp4)
    w, h = int(conf.get("width") or 1920), int(conf.get("height") or 1080)
    if not info.get("has_video"):
        problems.append("영상 스트림 없음")
    if info.get("width") != w or info.get("height") != h:
        problems.append(f"해상도 {info.get('width')}x{info.get('height')} != {w}x{h}")
    if not info.get("has_audio"):
        problems.append("오디오 스트림 없음")
    if dur < float(conf.get("min_clip_seconds") or 480):
        problems.append(f"길이 {dur:.1f}s < {conf.get('min_clip_seconds')}s")
    problems += chapter_problems(chapters)
    if not picked:
        problems.append("클립 0개")
    return {"ok": not problems, "problems": problems, "duration_sec": round(dur, 2),
            "width": info.get("width"), "height": info.get("height"), "fps": info.get("fps"),
            "has_audio": info.get("has_audio"), "clips": len(picked or [])}


# ---------------------------------------------------------------- 빌드
def build(db, picked: list, volume: int, *, conf: dict | None = None, now=None,
          slot_key: str = "longform-nyun-daily", run_date: str = "",
          work_dir: str | None = None, out_dir: str | None = None,
          upload: bool = True, write_db: bool = True) -> dict:
    """편성된 클립 → 롱폼 MP4·썸네일 → Storage → mp4_reviews(pending · format='longform') + mp4-wait 슬롯."""
    c = conf or nyun_longform_conf()
    now = now or datetime.now(KST)
    run_date = str(run_date or now.date().isoformat())[:10]
    if Image is None:
        raise RuntimeError("Pillow 가 필요합니다")
    chosen = list(picked or [])
    if not chosen:
        raise RuntimeError("클립이 없습니다")
    rid = str(uuid.uuid4())
    work = Path(work_dir or tempfile.mkdtemp(prefix="nyun_lf_"))
    work.mkdir(parents=True, exist_ok=True)
    out_root = Path(out_dir or REVIEW_DIR)
    out_root.mkdir(parents=True, exist_ok=True)
    out_mp4 = out_root / f"{rid}.mp4"
    out_jpg = out_root / f"{rid}.jpg"

    n = len(chosen)
    voice, rate = str(c.get("voice") or "en-US-AriaNeural"), str(c.get("rate") or "+10%")
    bgm = pick_bgm(c)
    intro_base = float(c.get("intro_sec") or 12.0)
    outro_base = float(c.get("outro_sec") or 12.0)
    card_base = float(c.get("title_card_sec") or 3.0)

    # 1) 새 TTS — 인트로 · 클립마다 한 문장 · 아웃트로(재사용/비진정성 정책 방어)
    intro_text = (f"Illusion time! Here are {n} optical illusions. "
                  "Stare at the center dot for 15 seconds and see what happens. Can your eyes be fooled?")
    intro_tts = work / "tts_intro.mp3"
    intro_tts_dur = synth_tts(intro_text, voice, rate, intro_tts)
    intro_len = max(intro_base, round(intro_tts_dur + 0.8, 1))
    clip_tts, clip_tts_durs, card_lens = [], [], []
    for i, clip in enumerate(chosen, 1):
        tts = work / f"tts_clip_{i:02d}.mp3"
        text = f"Illusion number {i}. {chart_name(clip.get('chart_type'), c)}."
        d = synth_tts(text, voice, rate, tts)
        clip_tts.append(tts)
        clip_tts_durs.append(d)
        card_lens.append(max(card_base, round(d + 0.5, 1)))
    outro_text = "Did your eyes fool you? Tell us in the comments. Subscribe for a new illusion every day."
    outro_tts = work / "tts_outro.mp3"
    outro_tts_dur = synth_tts(outro_text, voice, rate, outro_tts)
    outro_len = max(outro_base, round(outro_tts_dur + 0.8, 1))

    # 2) 챕터(실제 카드 길이 반영)
    chapters = build_chapters(chosen, c, intro_sec=intro_len, card_lengths=card_lens)

    # 3) 카드·오버레이 이미지
    intro_png = work / "card_intro.png"
    make_intro_card(c, n).save(intro_png, "PNG")
    outro_png = work / "card_outro.png"
    make_outro_card(c).save(outro_png, "PNG")

    # 4) 세그먼트 렌더
    segs = []
    seg = work / "seg_000_intro.mp4"
    make_card_segment(intro_png, intro_tts, intro_len, seg, c, bgm=bgm)
    segs.append(seg)
    clips_meta = []
    cursor = intro_len
    for i, clip in enumerate(chosen, 1):
        name = chart_name(clip.get("chart_type"), c)
        card_png = work / f"card_title_{i:02d}.png"
        make_title_card(c, i, n, name).save(card_png, "PNG")
        seg_card = work / f"seg_{i:02d}a_title.mp4"
        make_card_segment(card_png, clip_tts[i - 1], card_lens[i - 1], seg_card, c, bgm=bgm)
        segs.append(seg_card)
        clip_start = cursor + card_lens[i - 1]
        clip_dur = float(clip.get("duration_sec") or 0)
        clip_path = Path(str(clip.get("file_path") or ""))
        if not (clip_path.is_file() and clip_path.stat().st_size > 1000):
            raise RuntimeError(f"클립 MP4 파일 없음: {clip.get('upload_video_id')} ({clip_path})")
        info = _ffprobe_info(clip_path)
        if not info.get("has_audio"):
            raise RuntimeError(f"클립에 오디오 스트림 없음: {clip.get('upload_video_id')}")
        clip_dur = clip_dur or _ffprobe_duration(clip_path)
        ov_png = work / f"overlay_{i:02d}.png"
        make_overlay(c, i, n, name).save(ov_png, "PNG")
        seg_clip = work / f"seg_{i:02d}b_clip.mp4"
        make_clip_segment(clip_path, ov_png, clip_dur, seg_clip, c)
        segs.append(seg_clip)
        clips_meta.append({
            "review_id": str(clip.get("id") or ""), "video_id": str(clip.get("upload_video_id") or ""),
            "chart_type": str(clip.get("chart_type") or ""), "name": name,
            "title": str(clip.get("title") or "")[:120], "views": int(clip.get("views") or 0),
            "duration_sec": round(clip_dur, 2), "start_sec": round(clip_start, 2),
            "end_sec": round(clip_start + clip_dur, 2),
        })
        cursor += card_lens[i - 1] + clip_dur
    seg_out = work / "seg_999_outro.mp4"
    make_card_segment(outro_png, outro_tts, outro_len, seg_out, c, bgm=bgm)
    segs.append(seg_out)

    # 5) 합치기 + 음량 평준화 → 최종 MP4
    concat_and_normalize(segs, out_mp4, work, c)
    total_dur = _ffprobe_duration(out_mp4)

    # 6) 썸네일(조회수 상위 3편 프레임)
    frames = []
    for i, clip in enumerate(chosen[:3], 1):
        fp = work / f"thumbframe_{i}.jpg"
        at = max(0.5, float(clip.get("duration_sec") or 0) * 0.5)
        if extract_frame(Path(str(clip.get("file_path") or "")), at, fp):
            frames.append(fp)
    make_thumbnail(c, frames, n, total_dur).save(out_jpg, "JPEG", quality=92)

    # 7) 자체점검(이중 안전망 — 통과 못 하면 DB 적재 안 함)
    check = render_selfcheck(out_mp4, chapters, chosen, c)
    if not check["ok"]:
        raise RuntimeError("롱폼 자체점검 실패: " + "; ".join(check["problems"]))

    title = build_title(volume, n, c)
    description = build_description(title, chosen, chapters, c)
    sha = _sha256(out_mp4)
    size = out_mp4.stat().st_size
    used_ids = [str(cl.get("video_id") or "") for cl in clips_meta]
    meta = {
        "longform": True, "volume": int(volume), "clips": clips_meta, "chapters": chapters,
        "used_video_ids": used_ids, "clip_set_hash": clip_set_hash(used_ids),
        "clip_sum_sec": round(sum(float(cl.get("duration_sec") or 0) for cl in chosen), 2),
        "projected_sec": projected_seconds(chosen, c, card_lens), "duration_sec": round(total_dur, 2),
        "video_id": rid, "topic": f"Optical illusions compilation Vol.{int(volume)}",
        "memo": f"{n} optical illusions · {fmt_ts(total_dur)}",
        "selfcheck": check, "compiler": "scripts/longform_compiler.py",
    }

    video_url = thumb_url = ""
    if upload:
        from mw_a1_producer import upload_to_storage
        video_url = upload_to_storage(out_mp4, f"{rid}.mp4", "video/mp4")
        thumb_url = upload_to_storage(out_jpg, f"{rid}.jpg", "image/jpeg")

    review_id = rid
    if write_db:
        sql = f"""
        insert into public.mp4_reviews
          (id, channel, channel_name, title, file_path, video_url, thumb_url, duration_sec, size_bytes, file_hash,
           status, mark_overall, mark_summary, mark_result, mark_model, slot_key, run_date, source, format, meta)
        values (
          {lit(rid)}::uuid, {lit(CHANNEL)}, {lit(CHANNEL_CONFIG[CHANNEL]['name'])}, {lit(title[:190])},
          {lit(str(out_mp4))}, {lit(video_url)}, {lit(thumb_url)}, {round(float(total_dur), 2)}, {int(size)},
          {lit(sha)}, 'pending', '', '', '{{}}'::jsonb, 'longform-compiler', {lit(str(slot_key))},
          {lit(run_date)}::date, 'longform_compiler', 'longform',
          {lit(json.dumps(meta, ensure_ascii=False, default=str))}::jsonb
        )
        returning id::text as id
        """
        data = db.q(sql)
        if isinstance(data, list) and data:
            review_id = str(data[0].get("id") or rid)
        try:
            from mw_a1_producer import register_pending_slot
            job = {"channel": CHANNEL, "slot_key": str(slot_key), "run_date": run_date, "task_id": ""}
            reg = register_pending_slot(db, review_id, job, CHANNEL_CONFIG[CHANNEL])
            log("INFO", f"눈깜빡 롱폼 대기 슬롯 {reg.get('slot_key') or '-'} ({reg.get('skipped') or 'registered'}) — {review_id[:8]}")
        except Exception as error:  # noqa: BLE001 - 슬롯 등록 실패가 결재 적재를 막지 않는다
            log("WARN", f"눈깜빡 롱폼 대기 슬롯 등록 실패 {review_id[:8]}: {type(error).__name__}: {str(error)[:140]}")

    return {
        "ok": True, "mp4_review_id": review_id, "title": title, "description": description,
        "duration_sec": round(total_dur, 2), "chapters": chapters, "clips": clips_meta,
        "file_path": str(out_mp4), "thumb_path": str(out_jpg), "video_url": video_url, "thumb_url": thumb_url,
        "selfcheck": check, "meta": meta,
        "note": (f"눈깜빡 롱폼 Vol.{int(volume)} 생성 — {n}편 {meta['clip_sum_sec']:.0f}초 → "
                 f"{fmt_ts(total_dur)} · #mp4 결재 대기(pending · L)"),
    }


# ---------------------------------------------------------------- 매일 자동 감지 진입점
def maybe_compile(db, views: dict | None = None, now=None, slot_key: str = "longform-nyun-daily") -> dict:
    """핸들러가 매일 부른다 — 미달이면 skipped(빠른 종료), 누적 ≥ 480초면 1편 생성(pending)."""
    c = nyun_longform_conf()
    now = now or datetime.now(KST)
    if not c.get("enabled", True):
        return {"status": "skipped", "note": "눈깜빡 롱폼 컴파일 꺼짐(longform.enabled=false)", "link": "",
                "evidence": {"enabled": False}}
    open_row = has_open_longform(db)
    if open_row:
        return {"status": "skipped",
                "note": f"롱폼 결재 대기·승인 중 — {str(open_row.get('id') or '')[:8]} (동시 1편 원칙)",
                "link": "", "evidence": {"reached": True, "open_longform": str(open_row.get("id") or "")}}
    used = used_video_ids(db)
    candidates = select_candidates(db)
    plan = plan_volume(candidates, views or {}, used, c)
    ev = {"threshold_sec": plan["threshold"], "clip_sum_sec": plan["clip_sum_sec"],
          "eligible": plan["eligible"], "picked": len(plan["picked"]), "excluded": plan["excluded"]}
    if not plan["reached"]:
        parts = [f"대상 쇼츠 누적 {plan['clip_sum_sec']:.0f}초 / {plan['threshold']:.0f}초 미달 — "
                 f"적격 {plan['eligible']}편 중 {len(plan['picked'])}편 {plan['clip_sum_sec']:.0f}초"]
        if plan["excluded"]["used"]:
            parts.append(f"사용완료 {plan['excluded']['used']}편")
        if plan["excluded"]["low_views"]:
            parts.append(f"1,000회 미만 {plan['excluded']['low_views']}편")
        if plan["excluded"]["short"]:
            parts.append(f"단편 {plan['excluded']['short']}편")
        if plan["excluded"].get("no_chart"):
            parts.append(f"도표 종류 없음 {plan['excluded']['no_chart']}편")
        if plan["excluded"].get("chart_cap"):
            parts.append(f"도표 종류 상한 초과 {plan['excluded']['chart_cap']}편")
        return {"status": "skipped", "note": " · ".join(parts), "link": "",
                "evidence": {"reached": False, **ev}}
    if plan["clip_set_hash"] in prev_clip_hashes(db):
        return {"status": "skipped", "note": "이미 합친 영상 집합과 동일(중복 생성 방지)", "link": "",
                "evidence": {"reached": True, "duplicate_set": plan["clip_set_hash"], **ev}}
    volume = next_volume(db)
    res = build(db, plan["picked"], volume, conf=c, now=now, slot_key=slot_key,
                run_date=now.date().isoformat())
    evidence = {"reached": True, **ev, "chart_rounds": plan.get("chart_rounds") or {},
                "mp4_review_id": res["mp4_review_id"], "volume": volume,
                "duration_sec": res["duration_sec"], "chapters": len(res["chapters"]),
                "clip_set_hash": plan["clip_set_hash"], "selfcheck": res["selfcheck"], "title": res["title"]}
    return {"status": "done", "note": res["note"], "link": "", "evidence": evidence}


# ---------------------------------------------------------------- CLI(로컬 확인 전용)
def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true", help="DB 없이 로컬 JSON 후보로 편성 계획만 확인")
    ap.add_argument("--candidates", default="", help="후보 JSON 파일(테스트용)")
    ap.add_argument("--views", default="", help="views JSON 파일(테스트용)")
    args = ap.parse_args(argv)
    if args.plan and args.candidates:
        cands = json.loads(Path(args.candidates).read_text(encoding="utf-8"))
        views = json.loads(Path(args.views).read_text(encoding="utf-8")) if args.views else {}
        plan = plan_volume(cands, views, set())
        print(json.dumps({k: v for k, v in plan.items() if k != "picked"}, ensure_ascii=False, indent=1))
        print("picked:", len(plan["picked"]), "projected:", projected_seconds(plan["picked"]))
        print("chapters:", build_chapters(plan["picked"]))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
