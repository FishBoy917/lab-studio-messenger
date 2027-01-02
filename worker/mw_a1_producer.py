# -*- coding: utf-8 -*-
"""mw_a1_producer.py — A1 영상 사전제작 파이프라인 (2026-12-18)

흐름
  W1 슬롯(긴급 편성 `schedule_emergency` 또는 계획 슬롯) → job
  → 대본(Gemini 무료 텍스트, 실패 시 템플릿) → TTS·FFmpeg (`scripts/shorts_assembler.py`)
  → `D:\\LabStudio\\videos\\01_draft` → `02_review` → Supabase Storage(mp4-reviews)
  → 마크(GEMINI_API_KEY) 1차 시청각 검수 → 통과 시 `public.mp4_reviews` 에 pending(대표 승인 대기)
  → 핸들러 반환 evidence(mp4_review_id …) → 루틴 러너가 `schedule_runs` done(🟢) 기록

연결
  · worker/mw_routine_handlers.handle_produce(ctx) → run_production(...)
  · worker/mw_a1_followup.py (revision 재제작) → produce_video(...)
"""
from __future__ import annotations

import hashlib
import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

from mw_core import KST, REPO_ROOT, lit, log, proc_flags
from mw_channel_config import (AUTO_SOURCE_EXCLUDED, CHANNEL_CONFIG, CHANNEL_SHORT_NAME, DEFAULT_BGM_VOLUME,
                               NAME_TO_KEY, QUALITY_CONCRETE_NUMBER_CHANNELS, SHOP23_CHANNELS, SHOPPING_CHANNELS,
                               COMMA_FORMAT_CHANNELS, commerce_mode, get_channel, lh_sub_style, news_visual_mode,
                               short_name, script_rules as channel_script_rules, channel_audit_template)

VIDEO_ROOT = Path(os.environ.get("LAB_VIDEO_ROOT") or r"D:\LabStudio\videos")
DRAFT_DIR = VIDEO_ROOT / "01_draft"
REVIEW_DIR = VIDEO_ROOT / "02_review"
AUDIO_ROOT = Path(os.environ.get("LAB_AUDIO_ROOT") or r"D:\LabStudio\audio")
ASSEMBLER = REPO_ROOT / "scripts" / "shorts_assembler.py"

SUPABASE_URL = os.environ.get("LAB_SUPABASE_URL") or "https://odqxvjmllpmpbqgrdeyv.supabase.co"
SUPABASE_PUBLISHABLE = os.environ.get("LAB_SUPABASE_PUBLISHABLE") or "sb_publishable_C-tvYUG7dEcsb9mD3qygqA_0g58WkJk"
STORAGE_BUCKET = "mp4-reviews"

# W1 채널 키 → 제작 설정 (notes/channel-formats-spec.json · 6채널 기준 요약)
CHANNELS = CHANNEL_CONFIG      # 6채널 설정 단일 기준(worker/mw_channel_config.py)
# 2026-12-19: BGM 볼륨은 전역 상수 대신 채널별 CHANNEL_CONFIG[k]["bgm_volume"] — 기본값 DEFAULT_BGM_VOLUME(0.10)
FORMAT_VERSION = "v4 (구도F6+레고훅+BGM)"   # 대표님 지시 #56345 — BGM 적용 A1 파이프라인 생성 영상부터 v4 표기
NYUN_TRANSITION_SEC = 0.35   # 2026-12-25 CT — 눈깜빡 컷 전환 크로스디졸브(최소 0.3~0.4초 중 0.35초)
CARD_FONT_CHANNELS = ("lighthouse", "vector", "gakkeum")   # 2026-12-25 FN — 카드 3채널(카드·하단 자막 글꼴 Pretendard)
CARD_FONT_PATH = REPO_ROOT / "assets" / "fonts" / "Pretendard-Bold.otf"
CARD_FONT_PATHS = (str(CARD_FONT_PATH), r"C:\Windows\Fonts\Pretendard-Bold.otf")   # 2026-12-25 FN(v1.1) — 저장소 동봉 → 시스템 Pretendard 순서(카드와 자막이 같은 폰트를 고르게)
CARD3_MOTION_CHANNELS = ("lighthouse", "vector", "gakkeum")   # 2026-12-25 C3M — 카드 3채널 2D 모션 그래픽 적용 채널
CARD3_MOTION_TRANSITION = 0.30     # 장면 전환 크로스디졸브(초)
CARD3_MOTION_SLIDE_PX = 16         # 불릿·제목 슬라이드업 거리(px)
CARD3_PROGRESS_H = 12              # 상단 진행 바 두께(px)
CARD3_BACKDROP_DIM = 0.70          # 주제 배경 사진 어두운 오버레이(0.65~0.75)
CARD3_BACKDROP_DRIFT_PX = 8        # 배경 사진 좌우 미세 이동(±px)
CARD3_PROGRESS_COLORS = {          # 채널 테마 색 그대로 — 트랙=헤더색 20% 어둡게 · 채움=헤더 대비색
    "lighthouse": ((120, 58, 40), (255, 255, 255)),
    "vector": ((20, 24, 34), (255, 202, 46)),
    "gakkeum": ((120, 189, 106), (31, 36, 48)),
}


def _env_flag(name: str, default: bool = True) -> bool:
    v = (os.environ.get(name) or "").strip().lower()
    return default if not v else (v not in ("0", "false", "off", "no"))


def card3_motion_enabled() -> bool:
    """CARD3_MOTION_ENABLED — 카드 3채널 2D 모션 스위치(기본 켜짐 · 0/false/off 면 기존 정적 카드 렌더로 즉시 원복)."""
    return _env_flag("CARD3_MOTION_ENABLED", True)


def card3_sfx_enabled() -> bool:
    """CARD3_SFX_ENABLED — 효과음(whoosh·pop·ding) 스위치(기본 켜짐 · 0/false/off 면 효과음 없이 TTS·BGM 만)."""
    return _env_flag("CARD3_SFX_ENABLED", True)


def _fit_enabled() -> bool:
    """P1(VIDOPT 2027-01-02) — 조립기 자체 길이맞춤 스위치. 기본 OFF · PRODUCE_FIT_RANGE=1 일 때만 --fit-min/--fit-max 를 넘긴다."""
    return _env_flag("PRODUCE_FIT_RANGE", False)


def _card3_fps() -> str:
    """P3(VIDOPT 2027-01-02) — 카드모션 3채널 렌더 fps. env CARD3_FPS(예: 24) · 미설정/이상값이면 빈 문자열 = 현행 30 유지."""
    raw = str(os.environ.get("CARD3_FPS", "") or "").strip()
    if not raw:
        return ""
    try:
        v = int(raw)
    except ValueError:
        return ""
    return str(v) if 12 <= v <= 60 else ""

GEMINI_TEXT_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite")
GEMINI_VIDEO_MODELS = ("gemini-3.5-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash", "gemini-flash-latest")
AUDIT_INLINE_MAX_BYTES = 15 * 1024 * 1024      # 2027-01-02 VIDOPT P6 — inline 요청 총량 상한(Gemini 20MB 한도 안전 여유)

HANGUL_RE = re.compile(r"[\uac00-\ud7a3\u3130-\u318f]")

def _has_hangul(text) -> bool:
    return bool(HANGUL_RE.search(str(text or "")))


# ====================================================================== 공통 도우미
def _env(key: str) -> str:
    return (os.environ.get(key) or "").strip()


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
    return []


def _one(db, sql: str) -> dict:
    rows = _rows(db, sql)
    return rows[0] if rows else {}


def _jsonb(value) -> str:
    return lit(json.dumps(value, ensure_ascii=False, default=str)) + "::jsonb"


def _job_retry_context(db, job: dict) -> dict:
    """schedule_runs.evidence.fail — 이 슬롯의 자동 재시도 이력(force_alt·attempts). DB 오류는 조용히 {}."""
    slot_key = str(job.get("slot_key") or "").strip()
    run_date = str(job.get("run_date") or "").strip()[:10]
    if not slot_key or not run_date:
        return {}
    try:
        rows = _rows(db, "select coalesce(json_agg(row_to_json(x)), '[]'::json) as rows from ("
                         "select coalesce(evidence, '{}'::jsonb) as evidence from public.schedule_runs "
                         f"where slot_key = {lit(slot_key)} and run_date = {lit(run_date)}::date and attempt = 1 limit 1) x")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"재시도 이력 조회 실패 {slot_key}: {str(error)[:120]}")
        return {}
    ev = (rows[0].get("evidence") or {}) if rows else {}
    fail = ev.get("fail") if isinstance(ev, dict) else {}
    return fail if isinstance(fail, dict) else {}


def _recent_chart_types(db, limit: int | None = None) -> list[str]:
    """눈깜빡 전체 이력(승인·대기·보류)의 착시 종류(chart_type) — 최신 사용 순(맨 앞=가장 최근), 중복 없이.

    2026-12-24: 최근 5편 제한(RECENT_CHART_LIMIT=5) 폐지 — 기간 제한 없이 전 이력을 본다(8→14→15종 확장 + 전체 이력 제외 · 2027-01-02 troxler_fading).
    · mp4_reviews 의 meta.chart_type 또는 images[0].credit '(type)' 에서 읽는다.
    · 12-19 이전 공개분(EP.01 ebbinghaus · EP.03 checker_shadow · EP.05 cafe_wall)은 mp4_reviews 에 없으므로
      PUBLISHED_LEGACY_CHARTS 를 맨 뒤(가장 오래 쓴 것)에 붙인다 → pick_chart LRU 순환에서 가장 먼저 돌아온다.
    · limit 은 디버그·테스트용(기본 None = 전체 기간).
    """
    try:
        _lim = f" limit {int(limit)}" if limit else ""
        rows = _rows(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                         "select coalesce(meta->>'chart_type','') as chart_type, coalesce(meta->'images'->0->>'credit','') as credit "
                         "from public.mp4_reviews where channel = 'nyunkkambbak' and status in ('approved','pending','hold') "
                         f"order by created_at desc{_lim}) t")
    except Exception as error:  # noqa: BLE001
        log("WARN", f"눈깜빡 착시 이력 조회 실패: {str(error)[:120]}")
        rows = []   # 2026-12-24: DB 오류여도 아래 레거시 공개분 상수는 잃지 않는다(중복 차단 목적 유지)
    out: list[str] = []
    for row in rows:
        ct = str(row.get("chart_type") or "").strip()
        if not ct:
            m = re.search(r"\(([a-z_]+)\)", str(row.get("credit") or ""))
            ct = m.group(1) if m else ""
        if ct and ct not in out:
            out.append(ct)
    try:
        from mw_pillow_chart import PUBLISHED_LEGACY_CHARTS
    except Exception:  # noqa: BLE001
        PUBLISHED_LEGACY_CHARTS = ()
    for k in PUBLISHED_LEGACY_CHARTS:
        if k not in out:
            out.append(k)
    return out


def _chart_gate_context(recent_ct, chart_type) -> tuple[list, bool]:
    """제작회의 ②-c·QM ⑨-b에 넘길 '사용 이력'과 LRU 재사용 여부 — 2026-12-24.

    활성 15종을 전부 쓴 뒤에는 가장 오래 안 쓴 종류를 LRU로 다시 쓴다(pick_chart 의 `reversed(exclude)` 첫 활성 종류).
    **전 종을 다 썼고, 선정 종류가 바로 그 LRU(가장 오래 안 쓴 것)일 때만** 그 1종을 게이트 목록에서 빼고 넘긴다
    (선정용 exclude 는 전체 이력을 그대로 쓰고, 게이트에 넘기는 목록만 조정).
    미사용이 남았거나, 전 종 소진이라도 LRU 가 아닌 종류(예: 사전 지정된 최근 종류)가 들어오면
    목록을 그대로 넘겨 게이트가 차단하게 둔다.
    """
    ct = str(chart_type or "").strip()
    rec = [str(x) for x in (recent_ct or []) if str(x).strip()]
    try:
        from mw_pillow_chart import ACTIVE_CHARTS
        _active = list(ACTIVE_CHARTS)
    except Exception:  # noqa: BLE001
        _active = []
    _all_used = bool(_active) and set(_active).issubset(set(rec))
    _lru = next((k for k in reversed(rec) if k in _active), "")   # pick_chart LRU 와 같은 정의(가장 오래 안 쓴 활성 종류)
    if ct and _all_used and ct == _lru:
        return [k for k in rec if k != ct], True
    return rec, False


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"'{name}' 를 찾을 수 없습니다 (PATH 확인)")
    return found


def ffprobe_duration(path: Path) -> float:
    out = subprocess.run(
        [_tool("ffprobe"), "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, encoding="utf-8", errors="replace", **proc_flags(),
    )
    try:
        return float((out.stdout or "0").strip())
    except ValueError:
        return 0.0


def _rate_pct(rate: str) -> int:
    m = re.search(r"([+-]?\d+)", str(rate or "0"))
    return int(m.group(1)) if m else 0


TTS_CALIB_PATH = Path(__file__).resolve().parent / "state" / "tts_calib.json"
_TTS_CALIB_LOCK = threading.Lock()

def _char_rate(conf: dict) -> float:
    """한국어 TTS 대략 초당 글자 수(공백 제외) — 캘리브레이션 데이터 있으면 사용, 없으면 기본 5.0자/초 + rate(%) 반영."""
    m = re.search(r"([+-]?\d+)", str(conf.get("rate") or "0"))
    pct = int(m.group(1)) if m else 0
    
    # 캘리브레이션 데이터 확인
    try:
        if TTS_CALIB_PATH.exists():
            data = json.loads(TTS_CALIB_PATH.read_text(encoding="utf-8"))
            key = f"{conf.get('key')}|{pct:+d}"
            if key in data:
                return float(data[key]["chars_per_sec"])
            if "default" in data:
                return float(data["default"]["chars_per_sec"])
    except Exception:
        pass
    
    # 기본값
    return 5.0 * (1.0 + pct / 100.0)

def record_tts_calib(conf: dict, tts_chars: int, seconds: float) -> None:
    """렌더 실측(공백 제외 tts 글자수 ÷ 실제 길이)을 state/tts_calib.json 에 최근 10편 평균으로 누적."""
    if seconds <= 0 or tts_chars <= 0:
        return
        
    m = re.search(r"([+-]?\d+)", str(conf.get("rate") or "0"))
    pct = int(m.group(1)) if m else 0
    key = f"{conf.get('key')}|{pct:+d}"
    cps = tts_chars / seconds
    
    try:
        with _TTS_CALIB_LOCK:
            TTS_CALIB_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            if TTS_CALIB_PATH.exists():
                data = json.loads(TTS_CALIB_PATH.read_text(encoding="utf-8"))
            
            # 채널별 기록
            entry = data.setdefault(key, {"chars_per_sec": cps, "n": 1, "samples": [cps]})
            entry["samples"] = (entry.get("samples") or [])[-9:] + [cps]
            entry["chars_per_sec"] = sum(entry["samples"]) / len(entry["samples"])
            entry["n"] = len(entry["samples"])
            entry["updated"] = datetime.now(KST).isoformat()
            
            # 전체 기본값 기록
            default_entry = data.setdefault("default", {"chars_per_sec": cps, "n": 1, "samples": [cps]})
            default_entry["samples"] = (default_entry.get("samples") or [])[-9:] + [cps]
            default_entry["chars_per_sec"] = sum(default_entry["samples"]) / len(default_entry["samples"])
            default_entry["n"] = len(default_entry["samples"])
            default_entry["updated"] = datetime.now(KST).isoformat()
            
            TTS_CALIB_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as error:
        log("WARN", f"TTS 캘리브레이션 기록 실패: {str(error)[:120]}")


def _english_channel(conf: dict) -> bool:
    """영어 전용 채널인가 — worker/mw_channel_config.py 의 english/language 로 판단한다."""
    conf = conf or {}
    return bool(conf.get("english")) or str(conf.get("language") or "ko").strip().lower().startswith("en")


def cabinet_checkout(channel: str, today: str | None = None, exclude_page_ids=None) -> dict:
    """mw_cabinet.checkout 위임 래퍼 — selfcheck에서 monkeypatch 하기 쉽게 둔다."""
    from mw_cabinet import checkout
    return checkout(channel, today=today, exclude_page_ids=exclude_page_ids)


# 2026-12-28 WQ-1: mw_shop_queue 가 슬롯 생성 전에 실제 출고(체크아웃)해 detail 에 담아 둔 상품 필드 —
#   _run_planned_production 은 이 표시가 있으면 다시 출고하지 않고 그 상품으로 제작회의로 간다.
_CABINET_PRE_KEYS = ("topic", "memo", "link", "price", "cost", "hook", "valid_until", "cabinet_page_id",
                     "shorts_type", "commerce_mode", "shipping_fee", "delivery_days", "origin",
                     "product_info", "pre_images", "images", "image_kind", "sourcing_evidence", "margin_rate")


def _channel(channel_key: str) -> dict:
    return get_channel(channel_key or "")


# ====================================================================== job (W1 슬롯 → 제작 단위)
def job_from_slot(db, slot: dict, slot_key: str, run_date: str) -> dict:
    """W1 슬롯(schedule_plan 행)에서 제작 job 을 만든다. 긴급 편성은 detail 에 소재가 들어 있다."""
    d = slot.get("detail") or {}
    base = {"slot_key": slot_key, "run_date": run_date, "slot_title": slot.get("title") or "",
            "slot_start_min": slot.get("start_min")}
    if d.get("emergency"):
        ch = d.get("channel") or "vector"
        conf = _channel(ch)
        publish_track = str(d.get("publish_track") or "")
        # 제작회의 게이트 입력(선택) — 소싱에서 확보한 실물/공식 이미지·유효기간을 그대로 넘긴다.
        extra: dict = {}
        for key in ("images", "image", "source_images", "photos", "poster", "poster_url",
                    "official_image", "official_image_url", "image_kind", "valid_until",
                    "product_info", "specs", "spec", "selling_points", "cautions", "cost",
                    "shipping_fee", "delivery_days", "certification", "origin",
                    "pre_images", "mandatory_line", "extra_hint",
                    "hook", "price", "cabinet_page_id", "shorts_type", "cabinet", "commerce_mode",
                    "sourcing_evidence", "margin_rate", "cabinet_used_at", "cabinet_edit_retry",
                    "muse_prepared", "cardnews_prepared", "news_issue", "news_infographic", "news_source_name",
                    "news_source_date", "article_url", "meeting"):
            if d.get(key) not in (None, "", []):
                extra[key] = d.get(key)
        if not extra.get("valid_until"):
            for key in ("expires_at", "deadline"):
                if d.get(key):
                    extra["valid_until"] = d.get(key)
                    break
        return {**base, "channel": conf["key"], "channel_name": d.get("channel_name") or conf["name"],
                "topic": str(d.get("topic") or "").strip(),
                "memo": str(d.get("memo") or "").strip(),
                "link": str(d.get("link") or "").strip(),
                "task_id": str(d.get("task_id") or ""), "publish_track": publish_track,
                "source": "emergency", **extra}
    return {**base, "channel": "", "channel_name": "", "topic": "", "memo": "", "link": "",
            "task_id": "", "source": "plan"}


def _pending_queue_jobs(db, base: dict) -> list:
    """계획 슬롯용: 대기열(tasks)의 [긴급 영상제작]/[영상제작] pending 1건을 job 으로."""
    jobs = []
    rows = _rows(db, """
    select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from (
      select id::text as id, title, coalesce(description,'') as description, created_at::text as created_at
      from public.tasks
      where status = 'pending'
        and (title like '[긴급 영상제작]%' or title like '[영상제작]%')
        and created_at > now() - interval '1 day'
      order by created_at limit 4
    ) t
    """)
    for r in rows:
        text = (r.get("title") or "").replace("[긴급 영상제작]", "").replace("[영상제작]", "").strip()
        name, sep, topic = text.partition(" — ")
        if not sep:
            # 빈 주제 제목("[긴급 영상제작] 눈깜빡"·"[영상제작] 등대지기") — 채널명 접두로 채널을 찾고 topic=""
            matched = ""
            for nm in sorted(list(NAME_TO_KEY.keys()) + list(CHANNEL_CONFIG.keys()), key=len, reverse=True):
                if nm and text.startswith(nm):
                    matched = nm
                    break
            if matched:
                name, topic = matched, text[len(matched):].strip()
            else:
                name, topic = "오늘의 한 장", text
        conf = _channel(name.strip())
        jobs.append({**base, "channel": conf["key"], "channel_name": conf["name"],
                     "topic": topic.strip(), "memo": "", "link": "", "task_id": r.get("id") or "",
                     "description": r.get("description") or "",      # 제작회의 게이트가 이미지·유효기간을 찾는다
                     "source": "plan"})
    return jobs


def _draft_scripts() -> list[Path]:
    try:
        return sorted([p for p in DRAFT_DIR.glob("*.json") if p.is_file()], key=lambda p: p.stat().st_mtime)
    except OSError:
        return []


# ====================================================================== 대본
def _validate_script(data: dict, english: bool = False, conf: dict | None = None, news: bool = False) -> bool:
    if not isinstance(data, dict):
        return False
    rules = dict((conf or {}).get("script_rules") or {})
    if not rules:
        rules = dict(channel_script_rules("nyunkkambbak" if english else "vector"))
    forbid_hangul = bool(rules.get("forbid_hangul", english))
    subscribe_keywords = [str(k).lower() for k in (rules.get("subscribe_keywords") or [])] or (["subscribe"] if english else ["구독"])
    question_markers = [str(m) for m in (rules.get("question_markers") or [])] or ["?"]
    scenes = data.get("scenes")
    if not isinstance(scenes, list) or len(scenes) < 2:
        return False
    
    title = str(data.get("title") or "")
    if re.search(r"EP[.\s]?\d+", title, re.I) or re.search(r"제\s?\d+\s?(화|편)", title):
        return False
        
    if forbid_hangul and (_has_hangul(title) or 
                   any(_has_hangul(s.get("text")) or _has_hangul(s.get("tts")) 
                       for s in scenes if isinstance(s, dict))):
        return False

    clean = []
    for s in scenes[:8]:
        if not isinstance(s, dict):
            return False
        text = str(s.get("text") or "").strip()
        tts = str(s.get("tts") or "").strip()
        if not text or not (tts or text):
            return False
        
        # Check for episode numbers in first scene
        if len(clean) == 0 and (re.search(r"EP[.\s]?\d+", text + tts, re.I) or 
                               re.search(r"제\s?\d+\s?(화|편)", text + tts)):
            return False
            
        item = {"text": text[:90], "tts": (tts or text)[:220]}
        iq = str(s.get("image_query") or "").strip()
        if not iq:
            return False
        item["image_query"] = iq[:80]
        
        ip = str(s.get("image_prompt") or "").strip()
        if ip:
            item["image_prompt"] = ip[:220]
        for _k in (COMMA_SCENE_EXTRA_KEYS if _comma_conf(conf) else ()):
            _v = str(s.get(_k) or "").strip()
            if _v:
                item[_k] = _cut_words(_v, 24)      # 2026-12-24 FT — 단어 중간 잘림 방지(어절 경계)
        clean.append(item)
    
    data["scenes"] = clean
    last = data["scenes"][-1]
    tail_text = last.get("text", "") or ""
    tail = tail_text + " " + (last.get("tts", "") or "")
    
    comma = _comma_conf(conf)
    if not comma and not any(k in tail_text.lower() for k in subscribe_keywords):
        if not (news and any(k in tail.lower() for k in subscribe_keywords)):
            return False     # 비쉼표 채널: 기존 그대로(화면 자막 text 에 구독 필요) — 뉴스(news=True)는 낭독 tts 구독 안내도 인정
    if not any(m in tail for m in question_markers):
        return False
    if comma and not _comma_validate(data, conf):
        return False
    return True


def script_from_muse(payload: dict) -> dict:
    """뮤즈 결과 JSON(§3-3) → 대본 dict. 뉴스 경로는 이 대본만 쓴다(서버 대체 대본 없음)."""
    payload = payload if isinstance(payload, dict) else {}
    scenes = []
    for sc in (payload.get("scenes") or []):
        if not isinstance(sc, dict):
            continue
        text = str(sc.get("text") or "").strip()
        iq = str(sc.get("image_query") or "").strip() or str(sc.get("must_show") or "").strip() or "news scene"
        scenes.append({
            "text": text, "tts": str(sc.get("tts") or text).strip(), "image_query": iq[:80],
            "image_prompt": str(sc.get("image_prompt") or "").strip()[:220],
            "shot": str(sc.get("shot") or "person").strip() or "person",
            "image_mode": str(sc.get("image_mode") or "").strip(),
            "pool_tag": str(sc.get("pool_tag") or "").strip(),
            "reuse_of": int(sc.get("reuse_of") or 0),
            "must_show": str(sc.get("must_show") or "").strip()[:120],
            "must_not_show": str(sc.get("must_not_show") or "").strip()[:120],
        })
    script = {"title": str(payload.get("title") or "").strip(), "scenes": scenes}
    if str(payload.get("channel") or "") == "vector" and payload.get("track"):
        script["track"] = str(payload.get("track"))
    if payload.get("card_facts"):
        script["card_facts"] = [str(x) for x in (payload.get("card_facts") or []) if str(x).strip()]
    return script


def _news_muse_script(job: dict, payload: dict) -> dict:
    """뉴스 job용 뮤즈 대본 + scene_shots(shot·image_mode·reuse_of·pool_tag) + news_source 연결."""
    script = script_from_muse(payload)
    script["news_source"] = {"name": str(job.get("news_source_name") or ""),
                             "date": str(job.get("news_source_date") or job.get("run_date") or ""),
                             "url": str(job.get("article_url") or "")}
    shots = []
    for i, sc in enumerate(payload.get("scenes") or []):
        if not isinstance(sc, dict):
            continue
        shots.append({"scene": i + 1, "shot": str(sc.get("shot") or "person"),
                      "image_mode": str(sc.get("image_mode") or ""), "reuse_of": int(sc.get("reuse_of") or 0),
                      "pool_tag": str(sc.get("pool_tag") or ""), "image_url": str(sc.get("image_url") or ""),
                      "image_credit": str(sc.get("image_credit") or ""),
                      "must_show": str(sc.get("must_show") or ""), "must_not_show": str(sc.get("must_not_show") or "")})
    script["scene_shots"] = shots
    script["card_facts"] = [str(x) for x in (payload.get("card_facts") or []) if str(x).strip()]
    script["card_required"] = any(s.get("shot") in ("card", "official") for s in shots)
    return script


# ---------------------------------------------------------------- 2026-12-24 CN — 오늘의 한 장(가끔) 카드뉴스 대본
# 대표님 확정(2026-12-24): 소재·대본 생성은 뮤즈 전담 — 집 서버 LLM(compose_script)으로 카드뉴스 대본을 만들지 않는다.
CARDNEWS_TOTAL = 7                             # 표지 1 + 본문 4 + 요약 1 + 마무리 1
CARDNEWS_TTS_MIN, CARDNEWS_TTS_MAX = 92, 124   # 공백 제외 글자 수 (4.6자/초 × 20~27초)
CARDNEWS_BANNED_WORDS = ("무료", "0원")
# 2026-12-24 CN(v1.2) — 확정 규격표(N3 계약 §2-7 · N3-2 _validate_cardnews 와 같은 기준)
CARDNEWS_COVER_TITLE_MAX = 18
CARDNEWS_COVER_SUB_MAX = 26
CARDNEWS_HEAD_MAX = 16
CARDNEWS_LINE_MAX = 20
CARDNEWS_CTA_MAX = 20
_CARDNEWS_ZERO_RE = re.compile(r"(?<![\d.,])0\s*원")     # 단독 '0원' 만 — '150원' 금액 오탐 금지


def _cardnews_tts_chars(cardnews: dict) -> int:
    """카드뉴스 tts 7줄의 전체 글자 수(공백 제외)."""
    return sum(len(re.sub(r"\s+", "", str(x or ""))) for x in ((cardnews or {}).get("tts") or []))


def _cardnews_validate(cardnews: dict, conf: dict | None = None) -> bool:
    """오늘의 한 장 카드뉴스 대본(뮤즈 반환 JSON) 검증 — 확정 규격표(§2-7) · N3-2 _validate_cardnews 와 같은 기준.

    표지 1(제목 1~18자·부제 1~26자) + 본문 4(제목 1~16자·불릿 정확히 2줄·줄당 ≤20자) + 요약 3줄(≤20자)
    + 마무리(cta_sns.line — '구독' 정확히 1개·'저장' 0개·≤20자) + tts 7줄(공백 제외 92~124자, 마지막 줄에 질문·구독)
    + 출처 1개 이상(name·date 둘 다 필수) + 금지어(무료·단독 0원) 없음.
    """
    cn = cardnews if isinstance(cardnews, dict) else {}
    cover = cn.get("cover") if isinstance(cn.get("cover"), dict) else {}
    cards = cn.get("cards") if isinstance(cn.get("cards"), list) else []
    summary = cn.get("summary") if isinstance(cn.get("summary"), list) else []
    cta = cn.get("cta_sns") if isinstance(cn.get("cta_sns"), dict) else {}
    tts = cn.get("tts") if isinstance(cn.get("tts"), list) else []
    sources = [x for x in (cn.get("sources") or []) if isinstance(x, dict)
               and str(x.get("name") or "").strip() and str(x.get("date") or "").strip()]
    cover_t = str(cover.get("title") or "").strip()
    cover_sub = str(cover.get("sub") or "").strip()
    if not cover_t or len(cover_t) > CARDNEWS_COVER_TITLE_MAX or not cover_sub or len(cover_sub) > CARDNEWS_COVER_SUB_MAX:
        return False
    if len(cards) != 4 or len(summary) != 3 or len(tts) != CARDNEWS_TOTAL or not sources:
        return False
    for c in cards:
        c = c if isinstance(c, dict) else {}
        head = str(c.get("head") or "").strip()
        lines = [str(x).strip() for x in (c.get("lines") or []) if str(x).strip()]
        if not head or len(head) > CARDNEWS_HEAD_MAX or len(lines) != 2 or any(len(x) > CARDNEWS_LINE_MAX for x in lines):
            return False
    if any(len(str(x or "").strip()) > CARDNEWS_LINE_MAX or not str(x or "").strip() for x in summary):
        return False
    cta_line = str(cta.get("line") or "").strip()
    if cta_line.count("구독") != 1 or "저장" in cta_line or len(cta_line) > CARDNEWS_CTA_MAX:
        return False
    if not all(str(x or "").strip() for x in tts):
        return False
    if not (CARDNEWS_TTS_MIN <= _cardnews_tts_chars(cn) <= CARDNEWS_TTS_MAX):
        return False
    tail = str(tts[-1] or "")
    if "구독" not in tail or not any(m in tail for m in ("?", "요?", "까?", "나요", "세요")):
        return False
    blob = json.dumps({"cover": cover, "cards": cards, "summary": summary, "cta_sns": cta, "tts": tts,
                       "caption": cn.get("caption"), "title": cn.get("title")}, ensure_ascii=False)
    if "무료" in blob or _CARDNEWS_ZERO_RE.search(blob):
        return False
    return True


def _cardnews_scenes(cn: dict) -> list[dict]:
    """카드뉴스 대본(뮤즈 JSON) → 7장면 대본(scenes). 카드 글(text)과 해설 낭독(tts)을 분리한다."""
    cover = cn.get("cover") or {}
    cards = [c if isinstance(c, dict) else {} for c in (cn.get("cards") or [])][:4]
    summary = [str(x).strip() for x in (cn.get("summary") or [])][:3]
    cta = cn.get("cta_sns") if isinstance(cn.get("cta_sns"), dict) else {}
    tts = [str(x).strip() for x in (cn.get("tts") or [])]
    texts = [str(cover.get("title") or "").strip()] + [str(c.get("head") or "").strip() for c in cards] \
        + [summary[0] if summary else ""] + [str(cta.get("line") or "").strip()]
    scenes = []
    for i in range(CARDNEWS_TOTAL):
        scenes.append({"text": (texts[i] if i < len(texts) else "")[:90], "tts": (tts[i] if i < len(tts) else "")[:220],
                       "image_query": "life cardnews", "image_prompt": ""})
    return scenes


def _cardnews_muse_script(job: dict, payload: dict) -> dict:
    """오늘의 한 장 카드뉴스 — 뮤즈가 준 대본 JSON 만으로 script 를 만든다(집 서버 LLM 생성 금지)."""
    cn = payload if isinstance(payload, dict) else {}
    if not cn.get("sources"):
        src_n, src_d = str(job.get("news_source_name") or ""), str(job.get("news_source_date") or "")
        if src_n:
            cn = {**cn, "sources": [{"name": src_n, "date": src_d}]}
    return {"title": str(cn.get("title") or job.get("topic") or "").strip()[:90], "scenes": _cardnews_scenes(cn), "cardnews": cn}


def _cardnews_compose_blocked(job: dict, where: str = "") -> dict:
    """오늘의 한 장 카드뉴스 대본 없음·규칙 위반 — 서버 대체 대본 없이 deterministic 실패."""
    log("WARN", f"A1 카드뉴스 대본 차단({where}) — {job.get('channel_name') or job.get('channel')} · {str(job.get('topic') or '')[:40]}")
    return {"ok": False, "reason": "cardnews_script_invalid", "failure_class": "deterministic",
            "fail_cause": "cardnews_script_invalid",
            "verdict": {"overall": "fail", "summary": "뮤즈 카드뉴스 대본이 없거나 규칙에 맞지 않아 제작하지 않습니다(cardnews_script_invalid)",
                        "items": {}, "fatal_defects": ["cardnews_script_invalid"], "model": "precheck:cardnews_script_invalid",
                        "duration_probe": 0},
            "mp4": "", "video_url": "", "thumb_url": "", "duration": 0, "job": job,
            "title": str(job.get("topic") or "")[:120]}


def _cardnews_render_blocked(job: dict, bad: list | None = None, where: str = "render") -> dict:
    """오늘의 한 장 카드뉴스 카드 렌더 실패(하한 넘침·금지어·출처 없음 등) — 대체 이미지 소싱 없이 deterministic 차단.

    2026-12-24 CN(v1.2): 카드뉴스 장면은 generate_life_card(1080×1350) → 1080×1920 패드만 쓴다. 실패한 장면은
    match='mismatch'/'none' + 빈 path 로 돌아오고 여기서 끝낸다(Commons·Pollinations·사진 풀 대체 0 · 같은 대본 재시도 무의미).
    """
    log("WARN", f"A1 카드뉴스 렌더 차단({where}) — {job.get('channel_name') or job.get('channel')} · {str(job.get('topic') or '')[:40]} — "
                + ", ".join(f"#{r.get('scene')} {r.get('match')}" for r in (bad or []))[:140])
    return {"ok": False, "reason": "cardnews_render_failed", "failure_class": "deterministic",
            "fail_cause": "cardnews_render_failed",
            "verdict": {"overall": "fail", "summary": "카드뉴스 카드를 그리지 못해 제작하지 않습니다(cardnews_render_failed — 대체 이미지 소싱 없음)",
                        "items": {}, "fatal_defects": ["cardnews_render_failed"], "model": "precheck:cardnews_render_failed",
                        "duration_probe": 0},
            "mp4": "", "video_url": "", "thumb_url": "", "duration": 0, "job": job,
            "title": str(job.get("topic") or "")[:120]}


def _news_compose_blocked(job: dict, where: str = "") -> dict:
    """뉴스 경로 compose_script 금지(v4 확정 — 폴백 폐지): 대체 대본 대신 deterministic 실패를 돌려준다."""
    log("WARN", f"A1 뉴스 경로 compose_script 금지({where}) — {job.get('channel_name') or job.get('channel')} · {str(job.get('topic') or '')[:40]}")
    return {"ok": False, "reason": "muse_script_invalid", "failure_class": "deterministic", "fail_cause": "muse_script_invalid",
            "verdict": {"overall": "fail", "summary": "뮤즈 대본이 없거나 규칙에 맞지 않아 제작하지 않습니다(muse_script_invalid)",
                        "items": {}, "fatal_defects": ["muse_script_invalid"], "model": "precheck:muse_script_invalid", "duration_probe": 0},
            "mp4": "", "video_url": "", "thumb_url": "", "duration": 0, "job": job,
            "title": str(job.get("topic") or "")[:120]}


def _gakkeum_cardnews_blocked(job: dict, conf: dict) -> dict | None:
    """2026-12-24 N3 — 오늘의 한 장 카드뉴스 잡(cardnews_prepared)은 뮤즈 대본만.
    CN-6(_cardnews_muse_script) 적용 전에는 compose_script(서버 대본)로 새지 않도록 여기서 deterministic 차단(muse_script_invalid). CN-6 적용 후엔 None."""
    if str((conf or {}).get("key") or "") != "gakkeum" or not (job or {}).get("cardnews_prepared"):
        return None
    if "_cardnews_muse_script" in globals():
        return None                                     # CN-6 적용 후 — CN-6 elif 분기가 처리
    return _news_compose_blocked(job, "gakkeum_no_cn")


CONCRETE_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:원|만원|천원|억원|만\s*원|천\s*원|억\s*원|%|퍼센트|개월|일|년|세|명|회|시간|분|개)")


def _has_concrete_number(script: dict) -> bool:
    """등대지기 대본 구체 수치 규칙 — scene text·tts 에 '숫자+단위' 패턴이 1개 이상 있어야 한다."""
    text = " ".join(str((s or {}).get("text") or "") + " " + str((s or {}).get("tts") or "")
                    for s in (script.get("scenes") or []))
    return bool(CONCRETE_NUMBER_RE.search(text))


def _fallback_script(job: dict, conf: dict, target_sec: int) -> dict:
    topic = (job.get("topic") or job.get("title") or conf["name"] + " 새 소식").strip()
    topic = re.sub(r"^https?://\S+$", "새로 나온 소식", topic)
    memo = (job.get("memo") or "").strip()
    nums = re.findall(r"\d[\d,\.]*", topic + " " + memo)
    number = nums[0] if nums else "3"
    scenes = [
        {"text": f"{number}, 바로 확인해 보세요", "tts": f"{number}. {topic}. 지금 바로 확인해 보세요."},
        {"text": topic[:40], "tts": f"{topic}에 대해 짧게 정리해 드립니다."},
        {"text": "핵심만 짚어 드렸어요", "tts": "핵심만 빠르게 짚어 드렸어요. 직접 확인해 보시면 좋습니다."},
        {"text": "궁금하셨나요? 구독해 주세요", "tts": "여러분은 어떻게 생각하세요? 궁금하셨다면 구독하고 다음 편도 봐 주세요."},
    ]
    if _english_channel(conf):                       # 영어 채널 템플릿 폴백 — 15초 응시 체감형 3컷
        titles = conf.get("fallback_titles") or []
        title = (titles[sum(ord(c) for c in (topic or "")) % len(titles)] if titles else topic[:70])
        return {"title": title, "scenes": [
            {"text": "Stare for 15 seconds!", "tts": "15-second eye test! Stare at the center dot."},
            {"text": "Stare at the center dot", "tts": "Stare at the center dot. Don't blink."},
            {"text": "Did you see it? Subscribe!", "tts": "Did you see it? Tell me in the comments! Subscribe for more!"},
        ]}
    if target_sec >= 40:
        scenes = scenes[:1] + [
            {"text": "무엇이 바뀌었을까요?", "tts": "오늘 바뀐 내용을 쉬운 말로 하나씩 설명해 드릴게요."},
            {"text": topic[:40], "tts": f"{topic} 내용입니다. 어렵게 느껴지셨다면 이제 달라요."},
            {"text": "신청 방법도 간단해요", "tts": "신청 방법은 생각보다 간단해요. 가까운 주민센터나 누리집에서 확인하시면 돼요."},
            {"text": "주변에도 꼭 알려 주세요", "tts": "주변에도 꼭 알려 주세요. 부모님 댁도 한번 챙겨 보시고요."},
            {"text": "기한을 꼭 지켜 주세요", "tts": "기한을 꼭 지켜 주세요. 지나면 받기 어려울 수 있어요."},
            {"text": "더 자세한 내용은 공식 누리집에서", "tts": "더 자세한 내용은 공식 누리집에서 확인해 보세요."},
            {"text": "궁금하셨나요? 구독해 주세요", "tts": "도움이 되셨나요? 궁금한 점은 댓글로 알려 주시고 구독해 두세요."},
        ]
        scenes = scenes[:1] + scenes[1:]
    return {"title": topic[:70], "scenes": scenes}


BLINK_CHART_BRIEFS = {
    "afterimage": "보색 잔상(Complementary Afterimage): 2컷 = 고대비 보색 하트의 정중앙 빨간 점을 15초 응시. 3컷 = 완전 흰 화면(작은 십자) — 'Look at the white screen!' 처럼 결과를 확인시키고 질문·Subscribe.",
    "motion_aftereffect": "움직임 잔상(Motion Aftereffect): 2컷 = 검은·흰 소용돌이의 정중앙 점을 15초 응시. 3컷 = 정지한 회색 화면(작은 십자) — 'Look at the still gray screen — does it seem to move?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "cafe_wall": "카페 월(Cafe Wall) 기하 착시: 2컷 = 검은·흰 벽돌 사이 회색 가로줄눈의 정중앙 점을 15초 응시. 3컷 = 곧은 평행선 두 줄 확인 화면 — 'Are those lines really straight?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "hering": "헤링(Hering) 기하 착시: 2컷 = 방사선 무늬 위 두 세로 검은 선(실제로는 곧은 평행선)의 정중앙 점을 15초 응시. 3컷 = 방사선을 걷어낸 곧은 세로선 두 개 확인 화면 — 'Are those lines really straight?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "muller_lyer": "뮐러-라이어(Müller-Lyer) 기하 착시: 2컷 = 양 끝 깃 방향이 다른 두 가로선(실제 같은 길이)의 정중앙 점을 15초 응시. 3컷 = 깃을 뗀 두 가로선을 나란히 놓은 같은 길이 확인 화면 — 'Are the two lines the same length?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "ebbinghaus": "에빙하우스(Ebbinghaus) 기하 착시: 2컷 = 큰 원과 작은 원 사이 두 가운데 원(실제 같은 크기)의 정중앙 점을 15초 응시. 3컷 = 주변 원을 걷어낸 두 원만 나란히 놓은 같은 크기 확인 화면 — 'Are the two circles the same size?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "checker_shadow": "체커 그림자(Checker Shadow) 명도 착시: 2컷 = 체커판 파란 테두리 A 칸과 그림자 속 주황 테두리 B 칸 사이 정중앙 점을 15초 응시(A와 B는 실제 같은 회색). 3컷 = A·B 가 같은 회색임을 연결 띠로 보여 주는 확인 화면 — 'Are A and B the same shade of gray?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "ponzo": "폰조(Ponzo) 기하 착시: 2컷 = 수렴하는 기찻길 위 같은 길이 두 파란 막대 사이 정중앙 점을 15초 응시. 3컷 = 철로를 걷어낸 같은 길이 두 막대 확인 화면 — 'Are both bars the same length?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "hermann_grid": "허먼 격자(Hermann Grid) 명도 착시: 2컷 = 검은 사각형 사이 흰 길이 교차하는 격자의 정중앙 점을 15초 응시 — 교차점마다 회색 점이 보이다 사라진다. 3컷 = 교차점 하나를 확대한 흰 십자 결과 화면(회색 점은 없다) — 'Did you see gray dots at the corners?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "scintillating_grid": "섬광 격자(Scintillating Grid) 명도 착시: 2컷 = 검은 사각형·회색 선·교차점마다 흰 점이 있는 격자의 정중앙 점을 15초 응시 — 교차점에 까만 점이 반짝이는 듯 보인다. 3컷 = 교차점 하나를 확대한 흰 점 결과 화면 — 'Did the dots really turn black?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "zollner": "촐너(Zöllner) 기하 착시: 2컷 = 빗금 방향이 행마다 번갈아 다른 가로선 다섯(실제로는 모두 평행)의 정중앙 점을 15초 응시 — 선이 기울어 보인다. 3컷 = 빗금을 걷어 낸 곧은 평행 가로선 확인 화면 — 'Are these lines really parallel?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "poggendorff": "포겐도르프(Poggendorff) 기하 착시: 2컷 = 세로 막대에 가린 사선(실제로는 똑바로 이어진 한 직선)의 정중앙 점을 15초 응시 — 양쪽 사선이 어긋나 보인다. 3컷 = 막대 위를 지나 한 줄로 이어진 직선 확인 화면 — 'Do those two lines really line up?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "kanizsa_triangle": "카니자 삼각형(Kanizsa Triangle) 착시: 2컷 = 60도씩 잘린 검은 원 세 개의 정중앙 점을 15초 응시 — 가운데 밝은 삼각형이 떠 보인다. 3컷 = 잘린 원 세 개의 테두리와 점선 삼각형만 있는 확인 화면(그려진 삼각형은 없다) — 'Did you see a bright triangle?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "jastrow": "야스트로우(Jastrow) 크기 착시: 2컷 = 같은 크기의 곡면 조각 두 개를 위아래로 이어 놓은 정중앙 점을 15초 응시 — 아래 조각이 더 커 보인다. 3컷 = 두 조각을 같은 자리에 겹쳐 놓은 같은 크기 확인 화면 — 'Which one is bigger?' 처럼 결과를 확인시키고 질문·Subscribe.",
    "troxler_fading": "트록슬러 페이딩(Troxler's Fading): 2컷 = 회색 배경 가장자리의 흐릿한 색 원 다섯 + 정중앙 빨간 응시점을 15초 응시 — 응시 조건과 개인차에 따라 시야 가장자리의 색 원들이 흐려지며 사라지는 듯 보일 수 있다(실제로는 그대로 있다). 3컷 = 같은 자리 색 원 다섯이 또렷한 흰 테두리로 그대로 보이는 확인 화면 — 'Did the colors really vanish?' 처럼 결과를 확인시키고 질문·Subscribe.",
}


# 2026-12-25 SHP — 원산지(고시 정보) 정제: 비어 있거나 '상단 미'·'확인 필요' 같은 미확인 값이면 대본·자막에 쓰지 않는다.
# (없는 원산지를 '원산지는 별도 표기되지 않았습니다' 같은 추측 문구로 지어내는 것을 막는다 — 빈 값은 언급 자체를 안 한다.)
ORIGIN_EMPTY_MARKERS = ("확인 필요", "미표시", "미표기", "상단 미", "미확인", "별도 표기", "표기 없음", "없음")


def public_origin(value) -> str:
    """원산지 표기 정제 — 실제 원산지(중국·국내산 등)만 통과, 미확인·빈 값은 ''."""
    s = str(value or "").strip()
    if not s or any(m in s for m in ORIGIN_EMPTY_MARKERS):
        return ""
    return s[:40]


def _cabinet_facts(job: dict) -> str:
    """캐비넷 job의 대본 사실 근거 — 판매가·원가·배송·스펙·장점 합쳐 500자 이내."""
    try:
        pi = job.get("product_info") or {}
        parts = []
        if job.get("price") not in (None, ""):
            parts.append(f"판매가 {int(job['price']):,}원")
        cost = job.get("cost") if job.get("cost") not in (None, "") else pi.get("cost")
        # 2026-12-24 CF: 제휴 모드의 원가 칸은 배송비 포함 실제 구매가라 '원가'로 부르면 대본이 오해한다 — 사입 모드일 때만 넣는다
        if cost not in (None, "") and str(job.get("commerce_mode") or commerce_mode()) != "affiliate":
            parts.append(f"원가 {int(cost):,}원(배송 포함)")
        if job.get("delivery_days") or pi.get("delivery_days"):
            parts.append(f"배송 {job.get('delivery_days') or pi.get('delivery_days')}")
        og0 = public_origin(job.get("origin")) or public_origin(pi.get("origin"))   # 정제 후 빈 값이면 다음 후보
        if og0:
            parts.append(f"원산지 {og0}")
        specs = [str(x).strip() for x in (pi.get("specs") or []) if str(x).strip()]
        points = [str(x).strip() for x in (pi.get("selling_points") or []) if str(x).strip()]
        if specs:
            parts.append("스펙: " + " / ".join(specs))
        if points:
            parts.append("장점: " + " / ".join(points))
        return " / ".join(parts)[:500]
    except Exception:
        return ""


# ====================================================================== 쉼표 2채널 원조 포맷 (2026-12-23)
# (COMMA_FORMAT_CHANNELS 는 mw_channel_config 에서 import)
COMMA_PRICE_RE = re.compile(r"\d[\d,]*\s*원")
COMMA_NUM_UNIT_RE = re.compile(
    r"\d+\s*(?:개|세트|입|매|장|롤|팩|켤레|쌍|병|통|조|피스|포|버튼)|"
    r"\d+(?:\.\d+)?\s*(?:mAh|Wh|cm|CM|mm|ml|mL|kg|Hz|W|V|m|M|L|g|p|P|DPI|인치|G)(?![A-Za-z])|"
    r"(?<![A-Za-z0-9])[AB][3-6](?![0-9A-Za-z])")
# 2026-12-25 CM-1: 마우스 규격 토큰 DPI(5000DPI)·버튼(6버튼)·2.4G(G) 를 개수/규격 수치로 인정한다.
#   UGREEN 직구 1편(170c9910) 실측 — 상품 사실이 '블루투스 5.4+2.4G · 5000DPI · 6버튼' 뿐이라
#   좋은 LLM 제목("케이블 없이 5000DPI, 22,925원이면 끝")이 전부 반려되고 템플릿 폴백("블루투스")으로 떨어졌다.
COMMA_BAN_PHRASES = ("구성되어 있습니다", "되어 있습니다", "판매하고 있", "제공합니다",
                     "안내드립니다", "출시되었습니다", "소개합니다")
COMMA_QM_KEYS = ("item12_first2s_pain_hook", "item13_one_weakness", "item14_reviewer_tone",
                 "item15_question_subscribe", "item16_comma_layout", "item17_f6_composition")
COMMA_SCENE_EXTRA_KEYS = ("badge", "sub", "head", "deal")


def _comma_conf(conf: dict | None) -> bool:
    return bool(conf) and str(conf.get("key") or "") in COMMA_FORMAT_CHANNELS


def comma_is_resale(job: dict, conf: dict) -> bool:
    """사입 = 캐비넷 국내(comma) 이고 지금이 사입 모드일 때.

    2026-12-24 CF: COMMERCE_MODE=affiliate 면 국내(comma)도 제휴. job 에 출고 시점 스냅샷(commerce_mode)이 있으면 그 값을 따른다.
    """
    if not (bool(str((job or {}).get("cabinet_page_id") or "").strip()) and str((conf or {}).get("key") or "") == "comma"):
        return False
    mode = str((job or {}).get("commerce_mode") or commerce_mode()).strip().lower()
    return mode != "affiliate"


def comma_cta(job: dict, conf: dict) -> dict:
    fmt = (conf or {}).get("comma_format") or {}
    key = "cta_resale" if comma_is_resale(job, conf) else "cta_affiliate"
    base = ({"label": "구매 링크", "sub": "고정댓글", "chip": "구매 링크는 고정댓글"} if key == "cta_resale"
            else {"label": "프로필 링크", "sub": "허브", "chip": "프로필 링크 허브"})
    return {**base, **(fmt.get(key) or {})}


def comma_footer(job: dict, conf: dict) -> dict:
    """고정 푸터 2줄 — 출처(판매처·확인일)/채널명."""
    link = str((job or {}).get("link") or "").lower()
    store = ("쿠팡" if "coupang" in link else "알리익스프레스" if ("aliexpress" in link or "s.click" in link)
             else "올리브영" if "oliveyoung" in link
             else "도매꾹" if "domeggook" in link else "네이버 쇼핑" if "naver" in link else "상품")
    run_date = str((job or {}).get("run_date") or "").strip()[:10]
    if re.match(r"^\d{4}-\d{2}-\d{2}$", run_date):
        date_text = run_date.replace("-", ".")
    else:
        date_text = datetime.now(KST).strftime("%Y.%m.%d")
    channel = ((conf or {}).get("comma_format") or {}).get("footer_channel") or ""
    return {"source": f"정보: {store} 상품 페이지 [{date_text} 확인]", "channel": channel}


def _comma_facts(job: dict) -> str:
    """쉼표 대본 사실 근거 — 판매가·배송비·배송·원산지·스펙·장점·주의사항만.
    원가(cost)·마진율은 절대 넣지 않는다(시청자 노출 금지)."""
    try:
        pi = job.get("product_info") or {}
        parts = []
        if job.get("price") not in (None, ""):
            parts.append(f"판매가 {int(job['price']):,}원")     # 첫 항목 — selfcheck_cabinet 단언("상품 사실: 판매가 19,900원") 유지
        if job.get("shipping_fee") not in (None, ""):
            parts.append(f"배송비 {int(job['shipping_fee']):,}원")
        dd = job.get("delivery_days") or pi.get("delivery_days")
        if dd:
            parts.append(f"배송 {dd}")
        og = public_origin(job.get("origin")) or public_origin(pi.get("origin"))   # 정제 후 빈 값이면 다음 후보
        if og:
            parts.append(f"원산지 {og}")
        specs = _comma_public_specs(pi)
        points = [str(x).strip() for x in (pi.get("selling_points") or []) if str(x).strip()]
        cautions = [str(x).strip() for x in (pi.get("cautions") or []) if str(x).strip()]
        if specs:
            parts.append("스펙: " + " / ".join(specs))
        if points:
            parts.append("장점: " + " / ".join(points))
        if cautions:
            parts.append("주의: " + " / ".join(cautions))
        if job.get("topic"):
            parts.append("상품명 " + str(job.get("topic"))[:80])
        return " / ".join(parts)[:700]
    except Exception:
        return ""


def _comma_scene_images(pre_images) -> list:
    """쉼표 4구간 ↔ 실물 사진 2~4장 순환 배정 — 4장 [0,1,2,3] · 3장 [0,1,2,0] · 2장 [0,1,0,1]."""
    imgs = [str(p).strip() for p in (pre_images or []) if str(p or "").strip()]
    if not imgs:
        return []
    return [imgs[i % len(imgs)] for i in range(4)]


def _comma_title_ok(title: str) -> bool:
    """쉼표 제목 하드 검증 — 2026-12-26 SF(v1.2): 생활 고충 해결 훅 문장. 가격('원')·해시태그·EP/회차 금지, 6~90자.
    가격은 제목이 아니라 ④ 본문 후반·설명·고정댓글에만 둔다."""
    t = str(title or "").strip()
    if len(t) < 6 or len(t) > 90:
        return False
    if "#" in t:
        return False
    if COMMA_PRICE_RE.search(t):
        return False         # 2026-12-26 SF v1.2 — 제목에 가격('원') 금지(뮤즈 TASK-292 필수 2)
    if re.search(r"EP[.\s]?\d+|제\s?\d+\s?(화|편)", t, re.I):
        return False
    return True


def _comma_validate(data: dict, conf: dict | None = None) -> bool:
    """쉼표 4구간 대본 하드 검증 — 2026-12-26 SF(v1.2) 개정: 4장면·2줄 자막(≤12자)·
    ① 첫 2초는 생활 고충 훅(자막·낭독·badge·sub·head·deal 어디에도 가격 '원' 금지) · ③ '딱 하나' ·
    ④ 본문 후반에 가격(원) 유지 + 구독+좋아요+질문 · 금지 문구(공식몰 안내체) · 제목은 가격 없이 통과(생활 고충 훅 문장)."""
    if not isinstance(data, dict):
        return False
    scenes = data.get("scenes") if isinstance(data.get("scenes"), list) else []
    if len(scenes) != 4:
        return False
    if not _comma_title_ok(data.get("title")):
        return False
    for sc in scenes:
        if not isinstance(sc, dict):
            return False
        lines = [ln.strip() for ln in str(sc.get("text") or "").split("\n") if ln.strip()]
        if len(lines) != 2:
            return False
        if any(len(ln) > 12 for ln in lines):
            return False
    s0 = scenes[0]
    t0 = str(s0.get("text") or "") + " " + str(s0.get("tts") or "")
    if COMMA_PRICE_RE.search(t0):
        return False        # 2026-12-26 SF — 가격('원')은 ① 첫 2초가 아니라 ④ 본문 후반으로
    for _fld in ("badge", "sub", "head", "deal"):
        if COMMA_PRICE_RE.search(str(s0.get(_fld) or "")):
            return False    # 2026-12-26 SF v1.2 — ① 첫 프레임 표시 필드에도 가격('원') 금지(뮤즈 TASK-292 필수 1b)
    s2 = scenes[2]
    t2 = str(s2.get("text") or "") + " " + str(s2.get("tts") or "")
    if "딱 하나" not in t2:
        return False
    s3 = scenes[3]
    tt3 = str(s3.get("text") or "")
    t3 = tt3 + " " + str(s3.get("tts") or "")
    if not COMMA_PRICE_RE.search(t3):
        return False        # 2026-12-26 SF — 가격(원)은 ④ 장면(본문 후반)에 유지
    if "구독" not in t3 or "좋아요" not in t3:
        return False
    if not any(m in tt3 for m in ("?", "요", "나요", "까", "죠")):
        return False
    joined = " ".join(str(s.get("text") or "") + " " + str(s.get("tts") or "") for s in scenes)
    if any(b in joined for b in COMMA_BAN_PHRASES):
        return False
    return True


def comma_script_rules_text(job: dict, conf: dict) -> str:
    cta = comma_cta(job, conf)
    return (
        "\n[쉼표 쇼핑 쇼츠 대본 기준 — 4구간 고정 · 필수]\n"
        "- 위 공통 조건보다 이 쉼표 기준이 우선한다 — '장면 3~5개' → 정확히 4개, '마지막 장면 text·tts 모두에 구독' → 자막(text)은 질문만·'구독과 좋아요'는 음성(tts).\n"
        "- 장면은 정확히 4개다(①첫 2초 생활 고충 해결 훅 ②특징/스펙 ③⚠️ 딱 하나 아쉬운 점 ④가격·핵심 정리·질문·구독). 3개나 5개로 만들지 마라.\n"
        "- 각 장면의 \"text\"는 두 줄로 쓴다(줄바꿈 \\n). 한 줄은 9자 안팎(최대 12자). 4장면×2줄 = 8큐 리듬.\n"
        "- ① 첫 장면(첫 3초) — **스펙 나열 금지(하드 규칙)**: 크기·무게·소재·규격 숫자(cm·mm·kg·mAh·L·단·겹·개입 등)와 상품명을 늘어놓으며 시작하지 마라. "
        "지금 이 계절·생활의 불편과 **'이게 왜 필요한지'** 공감 1문장으로 시작한다(예: \"겨울 현관, 물기 그대로인가요?\", \"욕실 선반 녹슬었나요?\"). "
        "그다음 결과(해결된 모습·절약 금액)를 먼저 보여 주는 결과물 선공개로 잇는다. "
        "막연한 칭찬·과장·허위 체험담 금지 — 상품 사실(스펙·주의사항·상품명)로 확인되는 고충만 쓰고, 캐비넷 소구 이유(수요 근거·영상 훅)를 그대로 살린다. "
        "첫 장면에는 가격('원')을 쓰지 말고 개수·가격은 ④ 장면(본문 후반)으로 보낸다. 첫 장면은 상품 실물 전체 컷이다.\n"
        "- ② 둘째 장면: 특징·스펙 1~2개를 리뷰어 화법으로. 스펙 표·나열 금지. WHY(내가 이걸 고른 이유) 1문장을 tts 에 자연스럽게 넣는다.\n"
        "- ③ 셋째 장면: '⚠️ 딱 하나 아쉬운 점' 1문장만 — 첫 줄 자막은 \"딱 하나 아쉬움\". 단점은 상품 사실(주의사항·스펙·구성품·옵션·상품명)에서 **실제 구매 결정에 걸리는 제약 1가지**만 쓰고 지어내지 마라. "
        "\"사이즈 꼭 확인\"·\"구매 전 확인\"·\"설치 전 사이즈 확인\" 같은 일반 안내문·당부는 금지다(단점이 아니다). "
        "예: 봉집형 커튼 \"커튼봉 필요\"(봉집형은 커튼봉에 끼우는 방식) · 태양광 충전 \"햇빛 없는 그늘에선 충전이 멈춤\" · 건전지형 \"건전지 필요\" · 1개 구성 \"1개 구성\". "
        "예시 문구를 다른 상품에 그대로 복사하지 말고 그 상품의 사실에서만 뽑아 써라. "
        "구성품에 없다는 단정(\"별도 구매 필요\"·\"미포함\")은 상품 사실의 구성품·주의사항에 그렇다는 확인이 있을 때만 쓰고, 확인되지 않으면 \"커튼봉 필요\"처럼 방식에서 바로 이어지는 필요 조건까지만 쓴다. "
        "수치·성능·결함은 지어내지 마라. 옵션 표기(예: '옵션 검정색')는 단점이 아니므로 쓰지 말고, 상품 사실에서 제약을 뽑을 수 없을 때만 '사용 전 확인'처럼 확인 안내 1문장으로 둔다. "
        "③ 의 head·sub 도 단점 문장을 그대로 반복하지 말고 더 짧은 핵심어(예 \"커튼봉 필요\")로 쓴다.\n"
        "- ④ 넷째 장면: 첫 줄에 개수(또는 규격 수치)와 가격(예: \"1개 14,800원\") 또는 절약 금액을 넣고, 둘째 줄에 대상 맞춤 구체 질문"
        "(예 \"옷장에 뭐가 쌓였나요?\")을 넣는다. tts 는 그 질문 뒤에 \"구독과 좋아요 부탁드립니다.\" 로 끝낸다(tts 에도 가격을 말한다).\n"
        f"- CTA 칩 문구는 \"{cta['chip']}\" 이다.\n"
        "- 말투: '~끝'·'~금지'·'~아꼈어요'·'~마세요'·'~세요' 같은 리뷰어 화법(짧은 단문 존댓말). "
        "'~구성되어 있습니다'·'~입니다'·'~합니다' 공식몰·홈쇼핑 안내체 금지.\n"
        "- 원가(도매가)는 화면·음성 어디에도 쓰지 마라.\n"
        "- 제목(title)은 이 상품이 해결하는 **생활 고충 해결 한 줄 훅**이 드러나는 리뷰어 문장으로 쓴다"
        "(예: \"녹슨 욕실 선반, 못 없이 붙여 교체\", \"이불 쌓인 옷장 위, 접어 넣으면 끝\"). 가격('원')은 제목에 넣지 마라(개수·규격 표기는 허용 — 가격은 ④ 장면·설명·고정댓글에만). "
        "해시태그·EP 번호 금지. 상품 사실에 없는 고충·과장 금지.\n"
        "- 🔥 제목·첫 2초 엔진(하드): 제목과 ① 첫 장면의 첫 2초 자막(text)·낭독(tts)에는 조건(…면·…하면·…부터)·기간(…까지·겨울 내내·N년)·반전(…인 줄 알았는데·…가 아니다)·결과 약속(…하면 끝·…절약) 중 최소 2가지를 반드시 넣는다. "
        "과장·거짓·허위 클릭베이트 금지 — 상품 정보(스펙·주의사항)로 확인되는 사실과 구체 숫자·비교·기간만 쓰고, ①의 스펙 나열 금지·가격('원') 금지·제목 가격 금지 규칙은 그대로다.\n"
        "- 각 장면에 표시용 필드를 함께 넣는다: \"badge\"(≤10자: ①·②만 — 예 \"욕실 선반\"), \"sub\"(≤14자: ①·②만), "
        "\"head\"(≤12자: 카드 상단 큰 문구 — 그 장면 자막 text 두 줄에 없는 새 말로만 쓴다. ①은 생활 고충 훅을 다른 각도의 핵심어로 바꾼 말, 예 \"녹슨 선반 교체\"; 자막·tts 의 말을 그대로 옮기거나 비슷하게 바꿔 반복하면 안 된다), "
        "\"deal\"(①만 — 첫 프레임 해결 키워드 짧은 pill, 예 \"못 없이 부착\"; 가격·할인 금액 금지 — ①의 badge·sub·head·deal 어디에도 '원' 가격 금지).\n"
        "- 글자 수를 맞추려고 단어 중간에서 자르지 마라(나쁜 예: 'UGREEN 트리플 슬롯' -> 'UGREEN 트'). "
        "상품명이 길면 브랜드·핵심 명사만 골라 단어 경계에서 줄여 써라(예: \"UGREEN 스탠드\", \"트리플 스탠드\"). 말줄임표(...) 금지.\n"
        "- ③ 구간 badge 는 고정 \"딱 하나 아쉬운 점\", ④ 구간은 CTA 배지로 대체되므로 badge·sub 를 쓰지 않아도 된다.\n"
    )


_COMMA_INTERNAL_SPEC_RE = re.compile(
    r"^(?:제휴용|사입용|직구용|도매용|옵션(?:\s|$)|이미지\s*\d|평점\s*\d|상품평\s*\d|리뷰\s*\d|배송|무료배송|원가|도매가|기준가)|"
    r"(?:무료배송|HTTP\s*200|이미지\s*\d+\s*장|\d[\d,]*\s*원\s*(?:\(|$))")


def _comma_public_specs(pi: dict) -> list:
    """공개 스펙 목록 — 내부 표기(제휴용·사입용·직구용·옵션 …)와 검수용 메모(이미지 200…·평점…·상품평…·배송·원가·가격 표기)를 뺀다.
    시청자에게 보여 줄 상품 사실만 남긴다(템플릿 폴백 특징 선택·LLM 사실 근거 공용)."""
    out = []
    for x in (pi.get("specs") or []):
        s = str(x or "").strip()
        if s and not _COMMA_INTERNAL_SPEC_RE.search(s):
            out.append(s)
    return out


def _comma_weak_text(pi: dict) -> str:
    """템플릿 폴백 '딱 하나 아쉬운 점' 1문구 — 상품 사실의 주의사항(cautions)만 쓴다.
    cautions 가 없으면 스펙·옵션 표기(예: '옵션 검정색')를 단점으로 단정하지 않고 '사용 전 확인' 안내로 둔다(지어내기 금지)."""
    for c in (pi.get("cautions") or []):
        s = str(c or "").strip()
        if s:
            return s
    return "사용 전 확인"


# 2027-01-02(대표님 ①·② · 뮤즈 TASK-578 필수 보완 3) — 쉼표 ③컷 '딱 하나 아쉬움' 이 일반 안내문이면 LLM 대본을 반려한다.
# "사이즈 꼭 확인"·"구매 전 확인"·"설치 전 사이즈 확인" 같은 당부는 단점이 아니므로 다시 생성(다음 모델)으로 넘긴다.
_COMMA_GENERIC_WEAK_RE = re.compile(
    r"(?:사이즈|크기|치수)\s*(?:꼭\s*)?(?:확인|체크)|"
    r"(?:구매|주문|설치|사용)\s*전\s*(?:에\s*)?(?:사이즈\s*|크기\s*|치수\s*|꼭\s*)?(?:확인|체크)")


def _comma_weak_generic(script: dict) -> bool:
    """쉼표 대본 ③컷(셋째 장면)이 '사이즈 꼭 확인' 같은 일반 안내문인지 — text 둘째 줄·head·sub·tts 중 하나라도 걸리면 True."""
    try:
        scenes = script.get("scenes") if isinstance(script, dict) else None
        sc = scenes[2] if isinstance(scenes, list) and len(scenes) > 2 and isinstance(scenes[2], dict) else None
        if not sc:
            return False
        lines = [str(x).strip() for x in str(sc.get("text") or "").split("\n") if str(x).strip()]
        weak = lines[1] if len(lines) > 1 else ""
        fields = [weak, str(sc.get("head") or ""), str(sc.get("sub") or ""), str(sc.get("tts") or "")]
        return any(_COMMA_GENERIC_WEAK_RE.search(f) for f in fields if f)
    except Exception:
        return False


def _comma_hook_clean(hook: str) -> str:
    """캐비넷 영상 훅에서 가격('원')을 덜어 내고 ① 첫 2초 고충 훅 재료로 쓸 수 있게 정리한다(2026-12-26 SF v1.2 — 뮤즈 TASK-292 필수 1a).
    가격형 훅(예 '2개 12,370원이면 끝')은 고충 훅이 아니므로 정리 후 6자 미만이면 빈 문자열을 돌려 ① 재료에서 뺀다."""
    t = str(hook or "").strip()
    if not t or not COMMA_PRICE_RE.search(t):
        return t
    c = COMMA_PRICE_RE.sub(" ", t)
    c = re.sub(r"(?:이면|라면|부터|정도|만에|에)\s*(?=$|\s)", " ", c)
    c = re.sub(r"\s*,\s*", " ", c)
    c = re.sub(r"\s+", " ", c).strip(" ,·-/~")
    if c.endswith(" 끝"):
        c = c[:-2].strip()
    return c if len(c) >= 6 else ""


def _comma_fallback_script(job: dict, conf: dict) -> dict:
    """LLM 전 경로 실패 시 쉼표 4구간 골격 — 상품 사실에서만 채운다(지어내기 금지).
    2026-12-26 SF v1.2: ① 첫 2초 = 생활 고충 훅(가격 없음·가격형 캐비넷 훅은 _comma_hook_clean 으로 제외) · ④ 본문 후반 = 개수+가격 · 제목에 가격 없음.
    _comma_validate(구조 하드검증)를 통과하도록 만든다 — 품질(QM ⑫~⑰)은 보장하지 않는다."""
    pi = job.get("product_info") or {}
    topic = str(job.get("topic") or job.get("title") or "").strip()
    price = job.get("price")
    m_cnt = COMMA_NUM_UNIT_RE.search(topic)
    count = m_cnt.group(0).replace(" ", "") if m_cnt else ""
    p_txt = f"{int(price):,}원" if price not in (None, "") else ""
    first = f"{count} {p_txt}".strip() if (count and p_txt) else (p_txt or _cut_words(topic, 12) or "오늘의 꿀템")
    _raw_hook = str(job.get("hook") or "").strip()
    hook = _comma_hook_clean(_raw_hook)
    if _raw_hook and not hook:
        log("INFO", f"A1 쉼표 훅 가격 문구 제거 — ① 고충 훅 재료에서 제외: {_raw_hook[:40]!r}")
    hook1 = _cut_words(hook, 12) or _cut_words(topic, 12) or "사용 전 확인"
    cap2 = _cut_words(topic, 10) or "생활 고충 해결"
    if cap2 == hook1:
        cap2 = "생활 고충 해결"
    points = [str(x).strip() for x in (pi.get("selling_points") or []) if str(x).strip()]
    specs = _comma_public_specs(pi)
    feature = _cut_words((points or specs or [topic or "특징"])[0], 10) or "특징"
    weak = _cut_words(_comma_weak_text(pi), 10) or "사용 전 확인"
    question = "뭐가 궁금하세요?"          # 9자 완성형 — _comma_validate 질문 마커('?','요') 통과
    title = _cut_words(hook, 60) if len(hook) >= 6 else (_cut_words(topic, 60) or "오늘의 꿀템 정리")
    if not _comma_title_ok(title):
        title = _cut_words(topic, 60) or "오늘의 꿀템 정리"
    if not _comma_title_ok(title):
        title = "오늘의 꿀템 정리"
    if len(first) <= 12:
        cap1 = first
    else:
        # 규격 수치가 길면(예: 10000mAh 19,900원) 한 줄 12자에 다 안 들어간다 — 첫 줄에는 규격만, 가격은 낭독(tts)에 그대로 남긴다.
        cap1 = _cut_words(count, 12) or _cut_words(first, 12)
    return {"title": title[:90], "scenes": [
        {"text": f"{hook1}\n{cap2}", "tts": f"{hook or topic}.",
         "image_query": "product photo", "image_prompt": "product photo",
         "badge": (_cut_words(topic, 8) or "오늘의 꿀템"), "sub": count, "head": hook1, "deal": ""},
        {"text": f"특징 하나\n{feature}", "tts": f"{feature} — 이걸로 고른 이유예요. 스펙표 말고 딱 하나만 봤어요.",
         "image_query": "product detail", "image_prompt": "product detail", "head": _cut_words(feature, 12)},
        {"text": f"딱 하나 아쉬움\n{weak}", "tts": f"딱 하나 아쉬운 점은 {weak} 쪽이에요. 주문 전에 한 번 봐 주세요.",
         "image_query": "product check", "image_prompt": "product check", "head": _cut_words(weak, 12), "sub": _cut_words(weak, 14)},
        {"text": f"{cap1}\n{question}", "tts": f"핵심만 정리하면 {first}. {question} 구독과 좋아요 부탁드립니다.",
         "image_query": "product photo", "image_prompt": "product photo", "head": _cut_words(first, 12)},
    ]}


def _comma_appeal_line(job: dict) -> str:
    """2026-12-30 HK — 뮤즈 캐비넷 '수요 근거'·'영상 훅'의 소구 이유 1줄을 대본 프롬프트에 그대로 주입한다.
    첫 3초는 이 소구 이유를 살린 '지금 이 계절·생활 불편 + 왜 필요한지' 공감 1문장으로 시작(스펙 나열 금지)."""
    demand = " ".join(str((job or {}).get("sourcing_evidence") or "").split()).strip()
    hook = _comma_hook_clean(str((job or {}).get("hook") or "").strip())
    parts = []
    if demand:
        parts.append(f"수요 근거: {demand[:160]}")
    if hook:
        parts.append(f"영상 훅: {hook[:80]}")
    if not parts:
        return ""
    return ("- 이 상품의 소구 이유(뮤즈 캐비넷) — 첫 3초는 이 소구 이유를 그대로 살린 '지금 이 계절·생활 불편 + 왜 필요한지' 공감 1문장으로 시작하라. "
            "스펙(크기·무게·소재·규격 숫자) 나열로 시작하면 안 된다. 수요 근거의 내부 수치(검색량·경쟁강도·판매량·원가·마진)는 "
            "화면·음성에 인용하지 말고 '불편·왜 필요한지'만 살려라: " + " / ".join(parts) + "\n")


def _comma_vprompt(job: dict, conf: dict, target_sec: int, hook: str, cust_v: list, common: str) -> str:
    """쉼표 4구간 사진 대본 프롬프트 — 실물 사진 N장을 4구간에 순환 배분(비전 대본)."""
    _cfacts = _comma_facts(job)
    return (
            common + "\n조건:\n"
            + f"- 첨부한 실물 상품 실사 사진 {len(cust_v)}장을 아래 4구간에 배분한다(사진 {len(cust_v)}장 → 장면 4개). "
            "사진이 4장 이상이면 순서대로 1:1, 3장이면 1·2·3·1, 2장이면 1·2·1·2 순환 배치다.\n"
            + "- 각 장면의 text(두 줄, 한 줄 9자 안팎·최대 12자)·tts(장면당 3~5초)는 그 순번 사진에 실제로 보이는 상품 모습·구성 + "
            "상품 사실의 스펙만으로 써라. 사진에 없는 부품·배경·계절을 지어내지 마라.\n"
            + "- 각 장면의 image_query(영문 2~4단어 검색어)와 image_prompt(그 순번 사진에 보이는 것을 영어 실사 사진 묘사로, "
            "세로 9:16, 글자·로고·워터마크 없음, 160자 이내)를 함께 넣어라.\n"
            + f"- 전체 낭독 시간이 {target_sec}초 안팎(허용 {conf['min_s']}~{conf['max_s']}초)이 되게 분량을 맞춰라.\n"
            + (f"- 첫 장면(첫 3초)은 다음 생활 고충 훅으로 시작하라(가격 금지): {_comma_hook_clean(hook)}\n" if _comma_hook_clean(hook) else "")
            + _comma_appeal_line(job)
            + (f"- 상품 사실: {_cfacts}\n" if _cfacts else "")
            + comma_script_rules_text(job, conf)
            + "- 출력: {\"title\": \"제목\", \"scenes\": [{\"text\": \"첫째 줄\\n둘째 줄\", \"tts\": \"...\", "
              "\"image_query\": \"...\", \"image_prompt\": \"...\", \"badge\": \"...\", \"sub\": \"...\", "
              "\"head\": \"...\", \"deal\": \"\"}]}"
    )


def _comma_verdict_backstop(verdict: dict, conf: dict | None = None) -> dict:
    """쉼표 QM 응답 백스톱 — ⑫~⑰(COMMA_QM_KEYS) 중 빠졌거나 pass 가 True 가 아니면 강제 fail."""
    if not isinstance(verdict, dict):
        return verdict
    items = verdict.get("items") if isinstance(verdict.get("items"), dict) else {}
    missing = [k for k in COMMA_QM_KEYS
               if not (isinstance(items.get(k), dict) and items[k].get("pass") is True)]
    if missing and str(verdict.get("overall") or "").lower() == "pass":
        verdict["overall"] = "fail"
        fatal = verdict.setdefault("fatal_defects", [])
        if isinstance(fatal, list):
            for k in missing:
                if k not in fatal:
                    fatal.append(k)
    return verdict


def compose_script(job: dict, conf: dict, target_sec: int | None = None, extra_hint: str = "") -> tuple[dict, str]:
    """LLM(Gemini 무료 텍스트)로 대본 JSON 을 만들고, 검증 실패 시 템플릿으로 폴백한다.

    2026-12-24 DS(대표님 — 대사(대본) 생성은 뮤즈 전담): 뉴스 2채널(news_issue)은 이미 이 함수를 부르지 않는다
    (뮤즈 대본 _news_muse_script — produce_video 의 news_issue 분기). 남은 이 함수는 뉴스 외 4채널(눈깜빡·쉼표의자리·
    쉼표 직구템·오늘의 한 장)이 쓰는 구형 서버 대본 경로로, 뮤즈 대본 계약(확장) 전까지 예외적으로 유지한다.
    새 채널·새 경로에 서버 대본 생성을 다시 붙이지 않는다.
    """
    if target_sec is None:
        target_sec = int(round((conf["min_s"] + conf["max_s"]) / 2))
    topic = job.get("topic") or job.get("title") or job.get("slot_title") or ""
    memo = job.get("memo") or ""
    comment = job.get("comment") or ""
    link = job.get("link") or ""
    persona = ("당신은 유튜브 쇼츠 대본 작가입니다. 반드시 JSON 하나만 출력하세요.")
    english = _english_channel(conf)      # 2026-12-19: en-US 음성 채널(눈깜빡)은 영어 대본으로
    _is_comma = str(conf.get("key") or "") in COMMA_FORMAT_CHANNELS
    if str(job.get("publish_track") or "") == "shop23":
        extra_hint = (extra_hint + " / " if extra_hint else "") + "상품 쇼츠다. 마지막 1~2장면은 상품 정보 안내 컷이다 — 메모의 상품 효과·스펙을 사실만 골라 쓰고 가격·할인·구매 유도 문구는 넣지 마라."
    _cust = [str(p).strip() for p in (job.get("pre_images") or []) if str(p or "").strip()]
    if _cust:
        _facts = _cabinet_facts(job) if job.get("cabinet_page_id") else ""
        if not _facts:
            try:
                _pi = job.get("product_info") or {}
                _facts = " / ".join(str(x) for x in (_comma_public_specs(_pi) + (_pi.get("selling_points") or [])) if str(x).strip())[:300]
            except Exception:
                _facts = ""
        extra_hint = ((extra_hint + " / ") if extra_hint else "") + (
            f"이 영상은 실물 상품 상세 실사 사진 {len(_cust)}장(순서: " + ", ".join(Path(p).stem for p in _cust) + ")을 그대로 장면에 쓴다. "
            "각 장면의 text·tts·image_prompt는 그 상품의 실제 특징·스펙·구성·사용법만 다뤄라(사진에 나올 상품 본체·포장·구성). "
            "사진에 없는 야외·건조장·계절 배경·풍경을 지어내지 마라. image_prompt는 실물 상품 사진(상품 본체와 포장·구성)을 묘사하라."
            + (f" 상품 정보: {_facts}." if _facts else "")
        )
    _hook = str(job.get("hook") or "").strip()
    if _is_comma:
        _hook = _comma_hook_clean(_hook)      # 2026-12-26 SF v1.2 — 가격형 캐비넷 훅은 ①·제목 재료로 쓰지 않는다(뮤즈 TASK-292 필수 1a)
    if _hook:
        extra_hint = ((extra_hint + " / ") if extra_hint else "") + f"첫 3초 훅(그대로 또는 살려서): {_hook}"
    if _is_comma:
        # 2026-12-30 HK — 뮤즈 캐비넷 '수요 근거'(소구 이유 1줄)를 대본 프롬프트에 그대로 주입(첫 3초 훅 재료)
        _demand = " ".join(str(job.get("sourcing_evidence") or "").split()).strip()
        if _demand:
            # 2026-12-30 SZ v1.1(뮤즈 필수 보완): 텍스트 전용 경로에도 내부 수치 인용 금지 문장을 함께 넣는다
            extra_hint = ((extra_hint + " / ") if extra_hint else "") + (
                "소구 이유(뮤즈 캐비넷 수요 근거 — 첫 3초 훅에 그대로 살려라. "
                "수요 근거의 내부 수치(검색량·경쟁강도·판매량·원가·마진)는 화면·음성에 인용하지 말고 불편·왜 필요한지만 살려라): "
                + _demand[:160])
    common = (
        f"채널: {conf['name']} — 타겟: {conf['target']}\n"
        f"주제: {topic}\n"
        f"메모: {memo or '(없음)'}\n"
        + (f"참고 링크: {link}\n" if link else "")
        + (f"대표 수정 코멘트(반드시 반영): {comment}\n" if comment else "")
        + _revision_script_block(job)
        + (f"추가 지시: {extra_hint}\n" if extra_hint else "")
    )
    image_rule = (
        "- 각 장면에 \"image_query\"(영문 2~4단어 검색어, 예: \"checkershadow illusion\", \"checkerboard shadow squares\")를 반드시 넣어라 — Wikimedia 사진 검색에 쓴다.\n"
        "- 각 장면에 \"image_prompt\"(영문, 그 장면 내용·주제에 맞는 실제 사물/장면을 찍은 실사 사진 묘사, 세로 9:16 구도, 글자·로고·워터마크 없음, 160자 이내)도 넣어라.\n"
        "- 주제에 없는 사실을 지어내지 말고 과장하지 마라.\n"
        "- 제목에 EP·에피소드·회차 번호(예: EP.06, 6편, 제6화)를 넣지 마라. 채널 제목 형식(핵심 후크 한 문장 + 짧은 설명)으로 써라.\n"
        "- 출력: {\"title\": \"제목\", \"scenes\": [{\"text\": \"...\", \"tts\": \"...\", \"image_query\": \"...\", \"image_prompt\": \"...\"}]}"
    )
    if english:
        blink_brief = BLINK_CHART_BRIEFS.get(str(job.get("chart_type") or ""), BLINK_CHART_BRIEFS["afterimage"])
        prompt = (
            common + "\n조건:\n"
            "- 이 채널은 영어(en-US) 음성 채널이다. 화면 자막(text)과 낭독(tts)을 모두 아주 쉬운 영어 짧은 문장으로 써라.\n"
            "- 체험형 착시 25~30초 영상 — 장면은 정확히 3개다.\n"
            "  1컷(훅+응시 안내, 3~4초): text 는 영어 24자 이내에 숫자 15 포함(예: Stare for 15 seconds!), tts 는 영어 7~10단어.\n"
            "  2컷(15초 응시): 가운데 점만 보라는 안내만. text 24자 이내(예: Stare at the center dot!), tts 는 영어 8~12단어로 4~5초 안에 끝내라(15초 내내 말하지 않는다 — 정적 응시). 결과·정답 스포일러 금지.\n"
            "  3컷(결과 확인, 7~10초): 결과 확인 질문 + 시청자 질문 + 'Subscribe'. text 에 Subscribe 포함, tts 는 영어 16~22단어.\n"
            f"- 이 영상의 착시: {blink_brief}\n"
            "- 첫 장면 text·tts 에는 실제 숫자 15만 쓴다(EP 번호 금지).\n"
            "- 마지막 장면에는 시청자 질문과 'Subscribe' 안내(영어)를 **화면 자막(text)과 음성(tts) 모두에** 넣어라.\n"
            "- 🔥 ENGINE RULE (title + first 2 seconds — hard): the title AND the first 2 seconds of scene 1 (text + tts) must each include at least 2 of: CONDITION (if / when), DURATION (15 seconds), TWIST (your eyes fool you / it is not what you think), RESULT PROMISE (did it move? / see for yourself). No false or exaggerated clickbait — use only the real illusion and the real 15-second stare. Scene 1 text stays ≤24 chars with the number 15; title in English.\n"
            "- 🎯 TITLE OPENER RULE (A-or-B choice question — hard, 2027-01-02): the title MUST BEGIN with a short A-or-B choice question that uses the word \"or\" in its first words — e.g. \"Do the colors disappear or stay?\", \"Did it move or stay still?\", \"Is the dot moving or still?\". Keep the question about this illusion only (no false or exaggerated clickbait, English only). Title wording only — the 3 scenes, the 15-second countdown and the low-contrast stare screen stay exactly the same.\n"
            "- 제목(\"title\")도 반드시 영어로 쓴다. 한글·한국어 단어를 절대 쓰지 마라.\n"
            + image_rule
        )
    else:
        prompt = (
            common + "\n조건:\n"
            "- 장면 3~5개. 각 장면은 {\"text\": 화면 자막(짧게, 24자 이내), \"tts\": 낭독 문장(자연스러운 한국어, 40자 이내)}\n"
            f"- 전체 낭독 시간이 {target_sec}초 안팎(허용 {conf['min_s']}~{conf['max_s']}초)이 되게 분량을 맞춰라. "
            f"한국어 TTS 는 1초에 약 {_char_rate(conf):.1f}글자 → 전체 tts 글자 수(공백 제외)를 약 {int(round(target_sec * _char_rate(conf)))}자로 맞춰라.\n"
            "- 첫 장면 text·tts 에는 내용상 실제 숫자(개수·금액·기간 등, 예: 2, 3,500원)만 쓴다. EP 번호 같은 회차 숫자는 쓰지 마라. 내용에 숫자가 없으면 억지로 지어내지 말고 숫자 없이 쓴다.\n"
            "- 마지막 장면에는 시청자 질문과 '구독' 안내를 **화면 자막(text)과 음성(tts) 모두에** 넣어라.\n"
            "- 제목(\"title\")은 자연스러운 한국어 한 문장으로 쓴다.\n"
            + image_rule
        )
    _ck_kr = str(conf.get("key") or "")
    if not english and _ck_kr == "lighthouse":
        _lh_tgt = int(round(target_sec * _char_rate(conf)))
        _lh_min = int(round(float(conf["min_s"]) * _char_rate(conf)))
        _lh_max = int(round(float(conf["max_s"]) * _char_rate(conf)))
        prompt += ("\n[등대지기 대본·이미지 기준 — 필수]\n"
                   "- 문장은 다정한 해요체·짧은 단문으로 쓴다('~입니다/~합니다' 공고문체·반말·과장 광고 톤 금지). 한 화면 2줄 이하, 자막 한 줄 16자 이하.\n"
                   "- 주변 안내 문구를 흐름 중간에 2~3회 넣는다(예: \"주변 어르신께 꼭 알려 주세요\", \"부모님 댁도 챙겨 보세요\").\n"
                   "- 첫 3초는 시청자 상황·손익을 찌르는 손익 훅 1문장(통계·제목형 금지)으로 열고, 첫 장면에 핵심 숫자 1개를 넣는다. 영상 전체 서로 다른 숫자는 2개까지(날짜·기간 제외). ③ 장면에 \"오늘 내가 뭘 확인하면 되나\" 실익·행동 1줄(자막에 보이게). 마지막 장면 질문·구독.\n"
                   "- 🔥 제목·첫 2초 엔진(하드): 제목과 첫 장면의 첫 2초 자막·낭독에는 조건(…면·…부터·…안 하면)·기간(…까지·N년·N개월)·반전(…인 줄 알았는데·…가 아니다)·결과 약속(…받는다·…하면 끝) 중 최소 2가지를 넣는다. 과장·거짓·허위 클릭베이트 금지 — 기사·공식 발표의 사실과 숫자만 쓰고, 영상 전체 숫자 2개 상한(날짜·기간 제외)을 지킨다.\n"
                   "- 경제 주제는 전문 금융·정책 용어 대신 시니어 눈높이의 쉬운 생활 단어로 풀어 쓴다. 의료 진단·치료 지시, 투자 추천 금지.\n"
                   "- 이미지 구성: [앞: 인물 이미지] → [중간: 공식 이미지·자료] → [마지막: 인물 이미지]. 첫·마지막 장면의 image_prompt 는 50~70대 한국 시니어 인물이 나오는 실사 사진(일상 장면)으로, 중간 장면은 공식 자료·제도 설명에 맞는 실사·자료 이미지로 써라. 실제 정치인·연예인 등 실존 인물의 사진은 쓰지 마라.\n"
                   "- 기사·공식 발표 본문에 명시된 숫자 외의 수치·금액·대상은 지어내지 마라.\n"
                   + f"- 분량(필수): 이 채널의 허용 길이는 {conf['min_s']}~{conf['max_s']}초다. 장면은 5~6개(6개 초과 금지)로 쓰고 각 장면 tts 는 28~36자. "
                   + f"전체 tts 글자 수(공백 제외)를 {_lh_min}~{_lh_max}자(목표 {_lh_tgt}자)로 맞춰라 — 자동 계산 목표 글자수(이 범위)가 위 공통 조건의 '장면 3~5개·tts 40자 이내'와 이 가이드보다 우선한다. "
                   + f"전체가 {_lh_min}자보다 짧으면 {conf['min_s']}초에 못 미쳐 영상이 폐기된다.\n")
    elif not english and _ck_kr == "vector":
        prompt += ("\n[벡터 라이더 랩 대본·이미지 기준 — 필수]\n"
                   "- 주제 3트랙: A. 수익·생존(라이더 실질 수익·안전 최우선) / B. 뉴스·이슈(배달 플랫폼 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경 + 라이더 안전·현장 수익 직결만) / C. 공감·썰.\n"
                   "- 전체 길이 20~25초(절대 35초 초과 금지), 전체 tts 는 공백 제외 108~124자.\n"
                   "- 말투: 현장감 있는 동료 말투(짧고 직설, 공감 먼저).\n"
                   "- 장면 이미지는 9:16 실사 사진 · 한국 도시 거리 · 헬멧 쓴 라이더 · 한글 간판. 그림체(일러스트·만화·3D) 금지.\n"
                   "- 첫 컷(첫 이미지)에는 반드시 인물(헬멧 쓴 라이더)이 있어야 한다 — 첫 장면 image_prompt 에 헬멧 쓴 라이더 인물을 실사 사진으로 명시하라.\n"
                   "- 🔥 제목·첫 2초 엔진(하드): 제목과 첫 장면의 첫 2초 자막·낭독에는 조건(…면·…부터·…안 하면)·기간(…까지·N년·N개월)·반전(…인 줄 알았는데·…가 아니다)·결과 약속(…받는다·…하면 끝) 중 최소 2가지를 넣는다. 과장·거짓·허위 클릭베이트 금지 — 기사·사실에 있는 숫자만 쓰고, 영상 전체 숫자 2개 상한(날짜·기간 제외)을 지킨다.\n")
    elif not english and _is_comma:
        prompt += comma_script_rules_text(job, conf)
    _cust_v = [str(p).strip() for p in (job.get("pre_images") or []) if str(p or "").strip()]
    _cust_v = [p for p in _cust_v if Path(p).is_file()]
    if _cust_v and not english:
        vprompt = _comma_vprompt(job, conf, target_sec, _hook, _cust_v, common) if _is_comma else (
            common + "\n조건:\n"
            + f"- 첨부한 실물 상품 실사 사진 {len(_cust_v)}장을 순서대로 1장씩 장면으로 쓴다(사진 {len(_cust_v)}장 ↔ 장면 {len(_cust_v)}개).\n"
            "- 각 장면의 text(24자 이내)·tts(40자 이내)는 그 순번 사진에 실제로 보이는 상품 모습·구성 + 상품 정보의 스펙만으로 써라. 사진에 없는 부품·배경·계절을 지어내지 마라.\n"
            "- 각 장면의 image_prompt는 그 순번 사진에 보이는 것을 영어 실사 사진 묘사로 적어라(세로 9:16, 글자·로고·워터마크 없음, 160자 이내).\n"
            + f"- 전체 낭독 시간이 {target_sec}초 안팎(허용 {conf['min_s']}~{conf['max_s']}초)이 되게 분량을 맞춰라.\n"
            + (f"- 첫 장면은 다음 3초 훅으로 시작하라: {_hook}\n" if _hook else "")
            + (f"- 상품 사실: {_facts}\n" if _facts else "")
            + "- 첫 장면 text·tts 에는 내용상 실제 숫자만 쓰고 회차 번호는 쓰지 마라.\n"
            "- 마지막 장면에는 시청자 질문과 '구독' 안내를 화면 자막(text)과 음성(tts) 모두에 넣어라.\n"
            "- 제목(\"title\")은 자연스러운 한국어 한 문장으로 써라.\n"
            "- 출력: {\"title\": \"제목\", \"scenes\": [{\"text\": \"...\", \"tts\": \"...\", \"image_query\": \"...\", \"image_prompt\": \"...\"}]}"
        )
        try:
            from mw_gemini import call_gemini_images
            for vmodel in GEMINI_TEXT_MODELS:
                try:
                    raw_v = call_gemini_images(vmodel, persona, vprompt, _cust_v)
                    mv = re.search(r"\{.*\}", raw_v, re.S)
                    dv = json.loads(mv.group(0)) if mv else None
                    if (isinstance(dv, dict) and _validate_script(dv, english=english, conf=conf)
                            and len(dv.get("scenes") or []) == (4 if _is_comma else len(_cust_v))):
                        if _is_comma and _comma_weak_generic(dv):   # 2027-01-02 — ③컷이 '사이즈 꼭 확인' 같은 일반 안내문이면 반려(다음 모델)
                            log("WARN", f"A1 쉼표 ③컷 일반 안내문 반려({vmodel}) → 다음 모델")
                            continue
                        dv = {"title": str(dv.get("title") or topic)[:90], "scenes": dv["scenes"]}
                        if _has_hangul(dv["title"]):
                            return dv, f"gemini-vision:{vmodel}"
                except Exception as verror:  # noqa: BLE001
                    log("WARN", f"A1 사진 대본 {vmodel} 실패: {str(verror)[:140]}")
        except Exception as verror:  # noqa: BLE001
            log("WARN", f"A1 사진 대본 건너뜀 → 텍스트 대본: {str(verror)[:120]}")

    try:
        from mw_gemini import call_gemini
        for model in GEMINI_TEXT_MODELS:
            try:
                raw = call_gemini(model, persona, prompt)
                m = re.search(r"\{.*\}", raw, re.S)
                data = json.loads(m.group(0)) if m else None
                if _validate_script(data, english=english, conf=conf) and not (
                        conf.get("key") == "nyunkkambbak" and len(data.get("scenes") or []) != 3):
                    if _is_comma and _comma_weak_generic(data):   # 2027-01-02 — ③컷 일반 안내문 반려(다음 모델)
                        log("WARN", f"A1 쉼표 ③컷 일반 안내문 반려({model}) → 다음 모델")
                        continue
                    data = {"title": str(data.get("title") or topic)[:90], "scenes": data["scenes"]}
                    if not english and not _has_hangul(data["title"]):
                        log("WARN", f"A1 대본 제목이 한국어가 아님 → {model} 재시도: {data['title'][:40]!r}")
                        continue
                    return data, f"gemini:{model}"
            except Exception as error:  # noqa: BLE001 - 다음 모델로
                log("WARN", f"A1 대본 {model} 실패: {str(error)[:140]}")
        raw = call_groq_safe(persona, prompt)
        if raw:
            m = re.search(r"\{.*\}", raw, re.S)
            data = json.loads(m.group(0)) if m else None
            if _validate_script(data, english=english, conf=conf) and not (
                    conf.get("key") == "nyunkkambbak" and len(data.get("scenes") or []) != 3):
                if _is_comma and _comma_weak_generic(data):   # 2027-01-02 — ③컷 일반 안내문이면 groq 대본도 버린다(→ 템플릿 폴백)
                    log("WARN", "A1 쉼표 ③컷 일반 안내문 반려(groq) → 템플릿 폴백")
                    data = None
                if data is not None:
                    title_val = str(data.get("title") or topic)[:90]
                    if not english and not _has_hangul(title_val):
                        log("WARN", f"A1 대본 제목이 한국어가 아님 → groq 반려: {title_val[:40]!r}")
                    else:
                        return {"title": title_val, "scenes": data["scenes"]}, "groq"
    except Exception as error:  # noqa: BLE001
        log("WARN", f"A1 대본 LLM 실패 → 템플릿 폴백: {str(error)[:160]}")
    return (_comma_fallback_script(job, conf) if _is_comma else _fallback_script(job, conf, target_sec)), "template"


def call_groq_safe(persona: str, prompt: str) -> str:
    try:
        from mw_gemini import call_groq
        return call_groq(persona, prompt)
    except Exception:  # noqa: BLE001
        return ""


def _apply_mandatory_line(script: dict, line) -> dict:
    """필수 대사(job['mandatory_line'])를 대본에 글자 그대로 보장한다(2026-12-19 오늘의 한 장 2탄 전신).

    LLM 대본에 이미 있으면 그대로 두고, 없으면 마지막 '구독' 장면을 제외한 뒤쪽 장면의
    낭독(tts) 끝에 붙이고 화면 자막(text)을 그 문장으로 바꿔 넣는다(구독 장면은 건드리지 않는다).
    """
    line = str(line or "").strip()
    if not line or not isinstance(script, dict):
        return script
    scenes = script.get("scenes") or []
    for sc in scenes:
        if line in str(sc.get("tts") or "") and line in str(sc.get("text") or ""):
            return script
    if not scenes:
        return script
    for sc in scenes:            # 한쪽(자막 또는 낭독)에만 있으면 반대쪽에도 넣는다
        in_tts = line in str(sc.get("tts") or "")
        in_text = line in str(sc.get("text") or "")
        if in_tts and not in_text:
            sc["text"] = line[:90]
            log("INFO", "A1 필수 대사 자막 보강: " + line[:60])
            return script
        if in_text and not in_tts:
            tts_i = str(sc.get("tts") or sc.get("text") or "").strip()
            if tts_i and tts_i[-1] not in ".!?":
                tts_i += "."
            sc["tts"] = (tts_i + " " + line).strip()[:220]
            log("INFO", "A1 필수 대사 낭독 보강: " + line[:60])
            return script
    idx = len(scenes) - 2 if len(scenes) >= 2 else 0
    sc = scenes[idx]
    tts = str(sc.get("tts") or sc.get("text") or "").strip()
    if tts and tts[-1] not in ".!?":
        tts += "."
    sc["tts"] = (tts + " " + line).strip()[:220]
    sc["text"] = line[:90]
    log("INFO", "A1 필수 대사 자동 반영: " + line[:60])
    return script


# 2026-12-24 — compose_script 재합성(수치 재생성·글자수 조정·장면수 맞춤·길이 보정) 뒤 보존할 대본 메타 키
#   새 대본 dict 가 news_source·card_required 등 경로 표시를 잃어 card_only 뉴스 카드·차트 장면이
#   일반 사진 경로로 흘러 no_images 로 차단되던 버그 대응.
#   ※ scene_shots(장면별 샷 배정)는 제외 — 장면 수·내용이 바뀌는 재합성에 옛 배정을 붙이면 어긋난다.
#     뉴스(news_issue) 경로는 compose_script 재합성 자체가 없어(1753·1790·1806·1897행) 유실될 일이 없다.
SCRIPT_META_KEEP_KEYS = ("news_source", "card_required", "card_facts", "chart_type", "track", "product_images")


def _carry_script_meta(old: dict, new: dict) -> dict:
    """재합성된 새 대본(new)에 원본(old)의 메타 필드를 보존한다. new 에 이미 있으면 그대로 둔다."""
    if not isinstance(new, dict) or not isinstance(old, dict):
        return new
    for key in SCRIPT_META_KEEP_KEYS:
        if key in old and key not in new:
            new[key] = old[key]
    return new


# ====================================================================== 렌더 (shorts_assembler)
def _pick_bgm(bgm_dir: str, seed: str) -> str | None:
    """채널 BGM 풀(bgm/{channel}/)에서 01·02 를 번갈아 고른다. 전역 OFF(LAB_A1_BGM=0)면 None."""
    if (os.environ.get("LAB_A1_BGM") or "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    folder = AUDIO_ROOT / (bgm_dir or "")
    try:
        files = sorted(p for p in folder.glob("*.mp3") if p.is_file())
    except OSError:
        return None
    if not files:
        return None
    idx = sum(ord(c) for c in (seed or "")) % len(files)
    return str(files[idx])


def _fit_from_stdout(stdout: str) -> dict:
    """P1 — shorts_assembler 마지막 JSON 줄에서 자동 길이맞춤 지표를 읽는다(없으면 rounds 0)."""
    out = {"rounds": 0, "log": [], "rate_final": ""}
    for ln in reversed([x.strip() for x in str(stdout or "").splitlines() if x.strip()]):
        if not ln.startswith("{"):
            continue
        try:
            data = json.loads(ln)
        except ValueError:
            continue
        if isinstance(data, dict):
            try:
                out["rounds"] = int(data.get("fit_rounds") or 0)
            except (TypeError, ValueError):
                out["rounds"] = 0
            out["log"] = data.get("fit_log") if isinstance(data.get("fit_log"), list) else []
            out["rate_final"] = str(data.get("rate_final") or "")
        break
    return out


def _fit_of(render_out) -> dict:
    """render_video 반환 3번째 값(dict · 옛 stdout 문자열 · mock)을 fit 지표 dict 로 정규화한다."""
    if isinstance(render_out, str):
        return _fit_from_stdout(render_out)
    if isinstance(render_out, dict):
        try:
            rounds = int(render_out.get("rounds", render_out.get("fit_rounds", 0)) or 0)
        except (TypeError, ValueError):
            rounds = 0
        log_ = render_out.get("log")
        if not isinstance(log_, list):
            log_ = render_out.get("fit_log") if isinstance(render_out.get("fit_log"), list) else []
        return {"rounds": rounds, "log": log_, "rate_final": str(render_out.get("rate_final") or "")}
    return {"rounds": 0, "log": [], "rate_final": ""}


def _auto_fit_record(fit: dict, duration: float, rate_default: str, script: dict | None) -> dict:
    """P1 지표 — schedule_runs.evidence.auto_fit. script_chars 는 쇼핑 재렌더율 신호(대본 글자수 보정 실패)로 따로 추적한다."""
    fit = fit or {}
    try:
        rounds = int(fit.get("rounds") or 0)
    except (TypeError, ValueError):
        rounds = 0
    log_ = fit.get("log") if isinstance(fit.get("log"), list) else []
    initial = 0.0
    if rounds > 0 and log_ and isinstance(log_[0], dict):
        try:
            initial = float(log_[0].get("total") or 0.0)
        except (TypeError, ValueError):
            initial = 0.0
    if initial <= 0:
        initial = float(duration or 0.0)
    chars = sum(len(re.sub(r"\s", "", str(s.get("tts") or s.get("text") or "")))
                for s in ((script or {}).get("scenes") or []) if isinstance(s, dict))
    return {"rounds": rounds, "initial_sec": round(initial, 2), "final_sec": round(float(duration or 0.0), 2),
            "final_rate": str(fit.get("rate_final") or rate_default or ""), "script_chars": int(chars)}


def render_video(script: dict, conf: dict, video_id: str, channel_label: str,
                 rate_override: str | None = None, pre_images: list | None = None,
                 job: dict | None = None) -> tuple[Path, Path, dict, str, list]:
    """대본 JSON → 01_draft/<id>.json → TTS·FFmpeg → 01_draft/<id>.mp4 → 02_review/<id>.mp4 (+.srt).

    2026-12-19: 장면마다 실사/시각 이미지 1장 확보(mw_a1_images) → script_json.scenes[].image 로 전달.
    2026-12-19: pre_images(대표님 제공/편집 실사 컷)가 있으면 자동 소싱 대신 그 사진을 그대로 쓴다.
    반환 3번째 값은 조립기 마지막 JSON 줄의 자동 길이맞춤 지표 dict(P1) — {rounds, log, rate_final}.
    """
    DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    bgm = _pick_bgm(conf.get("bgm", ""), video_id) if script.get("bgm") is not False else None
    try:
        from mw_a1_images import ensure_scene_images
        images = ensure_scene_images(script, conf, video_id, str(script.get("title") or ""), log_fn=log, pre_images=pre_images)
    except Exception as error:  # noqa: BLE001 - 이미지 실패는 렌더를 막지 않는다(그라데이션 폴백)
        log("WARN", f"A1 장면 이미지 준비 실패 {video_id[:8]}: {type(error).__name__}: {str(error)[:140]}")
        images = []
    try:  # 2027-01-02 QG — 공통 품질 게이트 PRE: gate_enabled()일 때만 장면별 ai_video_ok 기록(기본 OFF 면 호출 0·동작 변화 0)
        if images:
            import mw_quality_gate as _qg
            _qg.annotate_scene_images(images, str(conf.get("key") or ""))
    except Exception as error:  # noqa: BLE001 - 게이트 오류는 렌더를 막지 않는다
        log("WARN", f"A1 품질게이트 PRE 판정 실패 {video_id[:8]}: {type(error).__name__}: {str(error)[:140]}")
    _cm_key = str(conf.get("key") or "")
    _cm_on = _cm_key in CARD3_MOTION_CHANNELS and card3_motion_enabled()   # 2026-12-25 C3M
    _cm_backdrop = ""
    if _cm_on:      # 주제 무료 배경 사진 슬롯 — 키 없음·실패·타임아웃 → "" → 채널 그라데이션 폴백(에러 없음)
        try:
            from mw_a1_images import card3_backdrop
            _cm_backdrop = card3_backdrop(str(script.get("title") or ""), video_id, log)
        except Exception as _err:  # noqa: BLE001
            log("WARN", f"A1 카드 모션 배경 실패 {video_id[:8]}: {type(_err).__name__}: {str(_err)[:120]}")
            _cm_backdrop = ""
    scenes_out = []
    _hold = ({"nyunkkambbak": {0: 3.2, 1: 15.0, 2: 7.2}}).get(str(conf.get("key") or ""), {})
    for idx, sc in enumerate(script.get("scenes") or []):
        item = dict(sc)
        if idx < len(images) and images[idx].get("path"):
            item["image"] = images[idx]["path"]
        if idx < len(images) and str(((images[idx] or {}).get("chart") or {}).get("type") or "") == "news_infographic":
            item["hide_channel"] = True      # 2026-12-24 FT — 카드 헤더가 채널명을 대신한다(영상 채널명이 카드 제목과 겹침 방지)
        if idx in _hold:            # 2026-12-21: 눈깜빡 3컷 최소 길이(1컷 3.2 · 2컷 15초 응시 · 3컷 7.2초)
            item["min_duration"] = _hold[idx]
        if script.get("cardnews"):  # 2026-12-24 CN — 오늘의 한 장: 9:16 풀 카드 · 채널명·베일 끔
            item["crop_mode"] = "pad"
            item["hide_channel"] = True
            item["no_veil"] = True
            # 2027-01-02 OP — 카드 제목과 똑같은 하단 자막 중복 제거(2026-12-25 CT 의 하단 낭독 자막 박스 끄기)
            item["no_subtitle"] = True
        _cm_meta = (((images[idx] or {}).get("chart") or {}).get("motion")) if idx < len(images) else None   # 2026-12-25 C3M — 카드 2D 모션 요소 메타
        if _cm_on and isinstance(_cm_meta, dict) and _cm_meta.get("elements"):
            item["card_motion"] = {"elements": _cm_meta.get("elements") or [], "panel_h": int(_cm_meta.get("panel_h") or 0),
                                   "canvas": _cm_meta.get("canvas") or [1080, 1920], "bg": _cm_meta.get("bg") or [255, 255, 255]}
        scenes_out.append(item)
    product_imgs = [str(p) for p in (script.get("product_images") or []) if str(p) and Path(str(p)).exists()]
    if product_imgs and scenes_out:
        n_last = min(2, len(scenes_out))
        for k in range(n_last):
            idx_last = len(scenes_out) - n_last + k
            scenes_out[idx_last]["image"] = product_imgs[k % len(product_imgs)]
            if idx_last < len(images):
                images[idx_last] = {**images[idx_last], "path": product_imgs[k % len(product_imgs)], "source": "product", "credit": "commerce_products", "match": "verified"}
    if job and job.get("news_issue") and script.get("scene_shots"):
        # 2026-12-24 N10b — 뉴스 2채널 장면별 편집 옵션: 인물·카드 pad 크롭
        # 2026-12-27 UD v8 — 카드·공식 장면도 하단 낭독 자막을 다시 켠다(2026-12-26 UD 의 no_subtitle 제거는 루다 메모 오기였다 · 대표님 확인)
        for idx, sh in enumerate(script.get("scene_shots") or []):
            if idx >= len(scenes_out) or not isinstance(sh, dict):
                break
            scenes_out[idx]["crop_mode"] = "pad"
            _shot = str(sh.get("shot") or "")
            if _shot in ("official", "card"):
                scenes_out[idx].pop("no_subtitle", None)
        if str(conf["key"]) == "vector":
            # 2026-12-27 UD v8 — 벡터 3·4장면은 완성 화면을 최소 2.5초 이상 읽을 수 있게 꼬리 여유(hold)를 붙인다
            for _i in (2, 3):
                if _i < len(scenes_out):
                    scenes_out[_i]["hold"] = 3.0
    script_json = {
        "title": script.get("title") or video_id,
        "voice": conf["voice"], "rate": rate_override or conf["rate"], "volume": "+0%",
        "accent": conf["accent"],
        "bgm": bgm,
        "bgm_volume": float(conf.get("bgm_volume") if conf.get("bgm_volume") is not None else DEFAULT_BGM_VOLUME),      # 채널별 BGM 볼륨(기본 0.10 = -20dB)
        "lufs": conf.get("lufs"),      # 채널 LUFS 목표 (등대·벡터·눈깜빡 -16 / 쉼표·가끔 -15)
        "scenes": scenes_out,
    }
    if script.get("cardnews"):
        script_json["motion"] = False      # 2026-12-24 CN — 카드뉴스 7장은 정적 카드 전환(줌 모션 끔)
    if job and job.get("news_issue"):
        # 2026-12-24 N10b — 뉴스 2채널 자막 상한(등대 2줄·52px·16자 / 벡터 2줄·18자) · 카드/공식 장면이 있으면 모션 끔
        if str(conf["key"]) == "lighthouse":
            script_json["sub_max_lines"] = 2
            script_json["sub_min_font"] = 52
            script_json["sub_max_chars"] = 16
            if lh_sub_style() == "two_tier":    # 2027-01-02 LH v4 — 2단 자막(옵션 · 기본 bar_line 유지 · 대표님 재확정 전 상시 전환 금지)
                script_json["sub_style"] = "two_tier"
        elif str(conf["key"]) == "vector":
            script_json["sub_max_lines"] = 2
            script_json["sub_max_chars"] = 18
        if any(str((sh or {}).get("shot") or "") in ("card", "official") for sh in (script.get("scene_shots") or [])):
            script_json["motion"] = False
    # 2026-12-25 C3M — 카드 3채널 2D 모션: 카드 장면이 하나라도 있으면 장면 전환·순차 등장·진행 바·배경·효과음 설정을 넘긴다
    if _cm_on and any(isinstance(s.get("card_motion"), dict) for s in scenes_out):
        _cm_track, _cm_fill = CARD3_PROGRESS_COLORS.get(_cm_key, CARD3_PROGRESS_COLORS["lighthouse"])
        script_json["card_motion"] = {
            "transition": CARD3_MOTION_TRANSITION, "reveal": 0.32, "slide_px": CARD3_MOTION_SLIDE_PX,
            "progress": {"h": CARD3_PROGRESS_H, "track": list(_cm_track), "fill": list(_cm_fill)},
            "backdrop": {"path": _cm_backdrop or "", "dim": CARD3_BACKDROP_DIM, "drift_px": CARD3_BACKDROP_DRIFT_PX},
            "sfx": {"enabled": card3_sfx_enabled()},
        }
        if _cm_key == "gakkeum":
            # 2027-01-02 OP — 오늘의 한 장: 0.0s부터 선명(요소 페익드·크로스디졸브 금지) · 상단 진행 바 유지
            script_json["card_motion"]["transition"] = 0.0
            script_json["card_motion"]["instant"] = True
        script_json["motion"] = False      # 줌(zoompan) 끔 — 움직임은 카드 모션 렌더러가 만든다(--no-motion 유지)
    if str(conf.get("key")) == "nyunkkambbak":
        # 2026-12-24 NM — 눈깜빡 착시 응시 흔들림 고정: 3컷 모두 줌 모션을 끈다(--no-motion). 응시 구간이 움직이면 착시가 깨진다.
        script_json["motion"] = False
        # 2026-12-25 CT — 눈깜빡 컷 전환(1→2·2→3)은 하드컷 대신 0.35초 크로스디졸브(정지 도표라 흔들림 없음 · --no-motion 유지)
        script_json["transition_sec"] = NYUN_TRANSITION_SEC
        # 2027-01-02 OP — 응시 구간(2컷) 상단 우측 반투명 카운트다운 15→1 기본 표시(스크립트에 값이 있으면 그대로)
        for _ci, _csc in enumerate(scenes_out):
            if _ci == 1 and isinstance(_csc, dict) and not isinstance(_csc.get("countdown"), dict):
                _csc["countdown"] = {"from": 15, "to": 1, "sync": True}
    _cfmt = (conf.get("comma_format") or {}) if conf["key"] in COMMA_FORMAT_CHANNELS else {}
    if _cfmt:
        script_json["style"] = _cfmt.get("style") or "comma"
        script_json["pitch"] = conf.get("pitch") or ""
        script_json["pad"] = _cfmt.get("pad")
        script_json["tail"] = _cfmt.get("tail")
        script_json["motion_zoom"] = _cfmt.get("motion_zoom")
        script_json["footer"] = comma_footer(job or {}, conf)
        script_json["cta"] = comma_cta(job or {}, conf)
    draft_json = DRAFT_DIR / f"{video_id}.json"
    draft_json.write_text(json.dumps(script_json, ensure_ascii=False, indent=1), encoding="utf-8")
    draft_mp4 = DRAFT_DIR / f"{video_id}.mp4"
    cmd = [sys.executable, "-X", "utf8", str(ASSEMBLER), "--script", str(draft_json), "--out", str(draft_mp4),
           "--channel", channel_label, "--srt", "--motion"]
    if str(conf.get("key") or "") in CARD_FONT_CHANNELS:
        _card_fp = next((fp for fp in CARD_FONT_PATHS if Path(fp).is_file()), "")
        if _card_fp:
            cmd += ["--font", _card_fp]   # 2026-12-25 FN — 카드 3채널 하단 자막 글꼴 Pretendard(저장소 동봉 → 시스템 경로 · 없으면 기존 폰트 폴백)
    if script_json.get("motion") is False:
        cmd.append("--no-motion")      # 2026-12-24 N10b — 카드/공식 장면 뉴스는 줌 모션 끔
    if script_json.get("lufs"):
        cmd += ["--lufs", str(script_json["lufs"])]
    _has_clip = any(isinstance(s.get("clip"), str) and str(s.get("clip")).strip() for s in scenes_out)
    if _has_clip:               # 2027-01-02 FLOW — 클립 씬이 있는 렌더에선 P1(--fit-min/--fit-max) 생략(고정 8초 클립과 충돌)
        pass
    elif _fit_enabled():          # 2027-01-02 VIDOPT P1 — 조립기 자체 길이맞춤(기본 OFF · PRODUCE_FIT_RANGE=1)
        cmd += ["--fit-min", str(conf["min_s"]), "--fit-max", str(conf["max_s"])]
    if str(conf.get("key") or "") in CARD3_MOTION_CHANNELS and _card3_fps():
        cmd += ["--fps", _card3_fps()]      # 2027-01-02 P3 — 카드모션 3채널 fps 경량화(env CARD3_FPS · 미설정=현행 30)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    run = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                         timeout=420, env=env, **proc_flags())
    if run.returncode != 0 or not draft_mp4.exists():
        raise RuntimeError("shorts_assembler 실패: " + ((run.stderr or run.stdout or "")[-600:]))
    fit_out = _fit_from_stdout(run.stdout or "")      # P1 지표 — fit 없으면 rounds 0
    review_mp4 = REVIEW_DIR / f"{video_id}.mp4"
    shutil.move(str(draft_mp4), str(review_mp4))
    srt_src = draft_mp4.with_suffix(".srt")
    if srt_src.exists():
        shutil.move(str(srt_src), str(review_mp4.with_suffix(".srt")))
    return review_mp4, draft_json, fit_out, (bgm or ""), images


# ====================================================================== Storage
def upload_to_storage(local_path: Path, key: str, content_type: str = "video/mp4") -> str:
    url = f"{SUPABASE_URL}/storage/v1/object/{STORAGE_BUCKET}/{key}"
    data = local_path.read_bytes()
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "apikey": SUPABASE_PUBLISHABLE,
        "Authorization": "Bearer " + SUPABASE_PUBLISHABLE,
        "Content-Type": content_type,
        "x-upsert": "true",
        "User-Agent": "lab-studio-a1/1.0",
    })
    with urllib.request.urlopen(req, timeout=180) as resp:
        resp.read()
    return f"{SUPABASE_URL}/storage/v1/object/public/{STORAGE_BUCKET}/{key}"


def delete_from_storage(key: str) -> bool:
    """Storage REST API로 mp4-reviews 객체 삭제(직접 SQL delete는 Storage가 42501로 막는다)."""
    if not key:
        return False
    url = f"{SUPABASE_URL}/storage/v1/object/{STORAGE_BUCKET}/{key}"
    req = urllib.request.Request(url, method="DELETE", headers={
        "apikey": SUPABASE_PUBLISHABLE,
        "Authorization": "Bearer " + SUPABASE_PUBLISHABLE,
        "User-Agent": "lab-studio-a1/1.0",
    })
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp.read()
        return True
    except Exception as error:
        log("WARN", f"Storage 삭제 실패 {key[:60]}: {str(error)[:160]}")
        return False


def _first_scene_end(mp4: Path) -> float:
    """동봉 SRT 첫 큐의 종료 시각(초) = 1장면이 끝나는 시각. SRT 가 없거나 못 읽으면 0.0."""
    try:
        text = mp4.with_suffix(".srt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0.0
    m = re.search(r"(\d\d):(\d\d):(\d\d)[,.](\d{3})\s*-->\s*(\d\d):(\d\d):(\d\d)[,.](\d{3})", text)
    if not m:
        return 0.0
    return int(m.group(5)) * 3600 + int(m.group(6)) * 60 + int(m.group(7)) + int(m.group(8)) / 1000.0


def make_thumbnail(mp4: Path, channel: str = "") -> Path:
    """썸네일 JPEG → <mp4>.jpg (poster 용).
    2026-12-27 UD v8 — 등대·벡터(카드 뉴스)만 1장면 완성 화면(4~5초)에서 캡처한다.
      · 1장면이 4.5초보다 짧으면 SRT 첫 큐 종료 시각 − 0.3초로 당긴다(최소 1.0초 · 2장면 전환 화면 방지).
      · 다른 채널은 기존 그대로 1초(→ 0초 폴백).
    """
    thumb = mp4.with_suffix(".jpg")
    ff = _tool("ffmpeg")
    stamps = ("1", "0")
    if str(channel or "") in ("lighthouse", "vector"):
        t = 4.5
        _end = _first_scene_end(mp4)
        if _end > 0.0 and (_end - 0.3) < t:
            t = max(1.0, round(_end - 0.3, 1))
        stamps = (f"{t:.1f}", "4.5", "5", "4", "1", "0")
    for ss in stamps:
        if thumb.exists():
            try:
                thumb.unlink()
            except OSError:
                pass
        run = subprocess.run(
            [ff, "-y", "-v", "error", "-ss", ss, "-i", str(mp4), "-frames:v", "1",
             "-q:v", "4", str(thumb)],
            capture_output=True, encoding="utf-8", errors="replace", **proc_flags(),
        )
        if run.returncode == 0 and thumb.exists() and thumb.stat().st_size > 2000:
            return thumb
    raise RuntimeError("썸네일 추출 실패: " + str(mp4))


# ====================================================================== 마크(Gemini) 1차 시청각 검수
AUDIT_PROMPT = channel_audit_template("comma")   # 호환용(기본 채널 템플릿) — 실제 _audit_prompt 는 채널별 템플릿 사용

# ⑨ 실사 사물 — 코드 백스톱: 장면 이미지가 하나도 실제 사진이 아니면(배경·그라데이션만) 마크 호출 전에 반려.
REAL_IMAGE_SOURCES = ("wikimedia", "pollinations", "pool", "reused", "product", "chart")

# 2026-12-24 FT — 마크 QM 3항목(깨진 글자·잘림/겹침·옵션 일치). 2026-12-24 루다 1차 눈 검수 반려 3건에서 도출.
FRAME_QM_KEYS = ("item18_no_tofu", "item19_no_truncation", "item20_option_match")
QM_FRAME_BLOCK = (
    "\n[공통 글자 틀·옵션 검수 — ⑱~⑳ · 위 [판정 규칙]의 ①~⑪(쉼표는 ⑫~⑰까지) 에 더해 ⑱~⑳ 도 모두 pass 여야 overall=\"pass\" 이며, "
    "아래 키를 items 객체 안에 추가해 판정하세요]\n"
    "⑱ 깨진 글자 금지(no_tofu): 자막·배지·카드·출처 어디에도 □·▯ 같은 깨진 글자(폰트가 못 그려 네모로 나온 문자)가 하나라도 보이면 fail — 함께 보낸 장면 스틸(최대 720px 축소본)에서 보여도 fail. "
    "기호는 '!', '-', '~', '·' 처럼 읽히는 문자여야 한다. "
    "예외는 맑은 고딕을 쓰는 채널의 고유 획 맞닿음('헤'의 ㅎ·ㅓ, '서'의 ㅅ·ㅓ처럼 원래 붙어 있는 글자)뿐이다 — 등대지기·벡터 라이더 랩·오늘의 한 장은 Pretendard 글꼴이라 이 예외가 적용되지 않는다. 그 밖에 축소본에서 글자가 뭉개져 읽을 수 없으면 fail.\n"
    "⑲ 글자 잘림·겹침·단어 깨짐 금지(no_truncation): 제목·배지·자막·카드 글자가 화면 밖으로 잘리거나 다른 글자와 겹치거나, "
    "한글 단어가 중간에서 줄바꿈(예: '자/식', '시/대')으로 끊겨 있으면 fail. 폭이 넘쳐 글씨를 자동으로 줄인 것(배지·제목 축소)은 잘림이 아니므로 fail 아님.\n"
    "⑳ 상품 옵션·색상 일치(option_match): 상품 사진이 나오는 영상은 제목·대본의 상품명(개수·슬롯 수·용량·사이즈·모델·색상)과 실제 장면 사진의 상품·문구·색상이 같아야 한다. "
    "다른 옵션 사진(예: 3슬롯 상품에 'Dual Slots' 2슬롯 사진 · 72L 보관함에 36L·110L 사진 · 10000mAh 파워뱅크에 5000mAh 표기 사진)이나 "
    "다른 색상(예: 민트 상품에 블랙·그레이 사진 · 검정 러닝화에 핑크·화이트/퍼플 사진)이 한 장면이라도 섞이면 fail. "
    "장면 설명(⑨-b)이 서로 다른 색상·용량·사이즈·브랜드를 언급했거나(예: 장면 3 '핑크 컬러', 장면 4 '화이트/퍼플 컬러') "
    "장면별로 하나씩만 봐서 옵션이 달라 보이지 않는다는 이유로 통과시키지 말고 영상 전체에서 **무조건 fail**이다. "
    "원산지(고시 정보): 상품 정보에 원산지가 있으면 그 원산지만 쓰고, 비어 있는데도 '원산지는 별도 표기되지 않았습니다'·'원산지 미표시'처럼 지어내거나 있는 원산지와 다르게 쓰면 fail(빈 원산지는 언급 자체를 하지 않는다). "
    "상품 사진이 없는 주제면 pass=true 로 하고 evidence 에 '해당 없음'이라 적어라.\n"
    "출력 JSON 의 items 안에 추가할 키: \"item18_no_tofu\":{\"pass\":true,\"evidence\":\"..\"}, \"item19_no_truncation\":{\"pass\":true,\"evidence\":\"..\"}, \"item20_option_match\":{\"pass\":true,\"evidence\":\"..\"}\n"
)


# 2026-12-24 N3 — 뉴스 2채널 QM ㉑~㉓(3초 훅·숫자 상한·실익·행동 1줄) — news_issue 한정
# 2026-12-25 FN — QM ㉔(쉬운 말: 어려운 금융·경제·행정 용어를 풀이 없이 쓰면 fail) 추가
# 2026-12-26 NB-13 — QM ㉕(1인칭 화법: 등대=시청자 1인칭 기준 정보 전달성 · 벡터=1인칭 시점 직접 전달) 추가
NEWS_QM_KEYS = ("item21_news_hook", "item22_number_cap", "item23_action_line", "item24_easy_words", "item25_first_person")
QM_NEWS_BLOCK = (
    "\n[뉴스 대본 계약 검수 — ㉑~㉕ · 위 [판정 규칙]의 ①~⑪(＋⑱~⑳) 에 더해 ㉑~㉔ · ㉕ 도 모두 pass 여야 overall=\"pass\" 이며, "
    "아래 키를 items 객체 안에 추가해 판정하세요] — ② 길이 판정은 코드가 ffprobe 로 잰 실측값이 우선한다(마크 ②는 참고).\n"
    "㉑ 첫 3초 훅(news_hook): 첫 3초(첫 문장)에 시청자 상황·손익을 찌르는 1문장이 자막·음성에 있는가? "
    "등대지기 = 통계·제목형 첫 문장(\"…가 79% 늘었습니다\") 금지, 첫 장면에 핵심 숫자 1개 포함 / "
    "벡터 = 현장 불편·문제 1문장(기사 요약·헤드라인 금지). 없으면 fail.\n"
    "㉒ 숫자 상한(number_cap): 영상 전체(title + 장면 text·tts + card_facts)에서 서로 다른 숫자가 2개 이하인가? "
    "날짜·기간 표현(YYYY-MM-DD · N년/YYYY년 · M월 단독/M월 D일 · N일 · N개월/N주)은 세지 않는다 · 한글 수사(한 푼·두 분) 제외 · "
    "카드 하단 출처 표기(출처: 언론사 · 날짜) 제외. 3개 이상이면 fail(코드 N6a 가 같은 규칙으로 먼저 거른다 — 통과분만 렌더됨).\n"
    "㉓ 실익·행동 1줄(action_line): 등대지기 = \"오늘 뭘 확인하면 되나\" 실익·행동 1줄이 ③(셋째) 장면 자막(text)에 있는가 / "
    "벡터 = 실전 대응·확인 포인트 1줄이 3장면이면 ③(마지막 장면) text 첫 줄, 4장면이면 ③ text 첫 줄에 있는가. "
    "벡터 배달 플랫폼(배민·배달의민족·쿠팡이츠·요기요·배달앱) 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경(바뀐다·신설·확대·축소·개편 포함 · 소비자 가격·배달 음식값·플랫폼 기업 주가·실적 제외) 뉴스면 ① 현장 라이더 입장의 현실적 우려 1줄이 첫 장면 자막·낭독에 있는가 — 사실 기반이어야 하고 출처 없이 '라이더들은 ~라고 우려한다'처럼 집단 발언으로 귀속하거나 허위·단정 비방·명예훼손 표현은 fail. 없으면 fail.\n"
    "㉔ 쉬운 말(easy_words): 등대지기 — 제목·자막(text)·카드 불릿(card_facts)·낭독(tts)에 시니어가 바로 알기 어려운 금융·경제·행정 전문용어가 풀이 없이 그대로 나오면 fail이다. "
    "예: '환헤지'·'수탁자 책임활동'·'전략적자산배분' 같은 말을 쉬운 생활 단어로 바꾸지 않거나 풀지 않고 쓴 경우(예: 환헤지 → '환율 방어'). "
    "제목·자막·카드 불릿은 괄호로 짧게 풀어 쓴 것도 pass('환헤지(환율 변동 대비)' 형식 허용) — 낭독(tts)은 괄호를 읽지 않으므로 쉬운 생활 단어로 바꾸거나 말로 풀어 쓴 것만 pass(예: '환헤지, 즉 환율 변동에 대비하는 조치'). "
    "국민연금·기초연금·국민연금공단·기금운용위원회 같은 기관·제도 이름은 그대로 둬도 pass. "
    "벡터 라이더 랩은 수수료·정산·배달료 같은 현장 용어는 허용하고, 현장에서 안 쓰는 어려운 금융·법률 용어만 같은 기준으로 본다.\n"
    "㉕ 1인칭 화법(first_person): 등대지기 = 화법이 시청자 자신(1인칭 기준)의 정보 전달성 — '내가 받을 수 있는지 / 내 연금·지원금이 어떻게 바뀌는지 / 내가 뭘 챙겨야 하는지' 시점인가? 제3자 기사 전달체·뉴스 요약체(\"정부가 ~를 발표했습니다\")로만 전하면 fail. \\n"
    "벡터 라이더 랩 = 화법이 1인칭 시점 직접 전달 — 제3자 뉴스 요약이 아니라 현장 라이더 본인이 직접 말하고 전하는 느낌('내 콜·내 단가·우리가 현장에서 겪는 일')인가? 기사 요약·보도체로만 전하면 fail.\\n"
    "출력 JSON 의 items 안에 추가할 키: \"item21_news_hook\":{\"pass\":true,\"evidence\":\"..\"}, "
    "\"item22_number_cap\":{\"pass\":true,\"evidence\":\"..\"}, \"item23_action_line\":{\"pass\":true,\"evidence\":\"..\"}, "
    "\"item24_easy_words\":{\"pass\":true,\"evidence\":\"..\"}, \"item25_first_person\":{\"pass\":true,\"evidence\":\"..\"}\n"
)


def _news_verdict_backstop(verdict: dict) -> dict:
    """2026-12-24 N3 · 2026-12-25 FN · 2026-12-26 NB-13 — 뉴스 2채널 ㉑~㉕ 이 빠졌거나 pass 가 아니면 강제 반려(overall=fail) + 사유(fatal_defects)."""
    if not isinstance(verdict, dict):
        return verdict
    items = verdict.get("items") if isinstance(verdict.get("items"), dict) else {}
    missing = [k for k in NEWS_QM_KEYS if not (isinstance(items.get(k), dict) and items[k].get("pass") is True)]
    if missing:
        verdict["overall"] = "fail"
        fatal = _fatal_list(verdict)
        for k in missing:
            if k not in fatal:
                fatal.append(k)
        verdict["fatal_defects"] = fatal
    return verdict


def _fatal_list(verdict: dict) -> list:
    """fatal_defects 정규화 — 문자열이면 통째로 1개, 리스트면 문자열 12개까지, 그 밖은 빈 목록."""
    f = (verdict or {}).get("fatal_defects") if isinstance(verdict, dict) else None
    if isinstance(f, str):
        return [f][:12] if f.strip() else []
    if isinstance(f, list):
        return [str(x) for x in f][:12]
    return []


# 2026-12-25 SHP v1.1 — 쇼핑 2채널 옵션 교차 모순 검출(장면 간 옵션 집합이 다를 때만 반려 · 뮤즈 TASK-189 필수 보완 3)
#  · 한 장면 안의 슬래시 조합('화이트/퍼플 컬러')은 **한 옵션(컬러웨이)** 으로 본다 → 모든 장면이 같으면 통과.
#  · 일상 색상 표기(검정·흰색·노랑·빨강·파랑·초록 …)를 표준색 이름으로 정규화(검정=블랙 · 흰색=화이트 …).
#  · '배경·소품·조명·바탕·테두리·글자·자막·박스·아이콘' 색상 언급은 옵션이 아니므로 뺀다.
#  · '5000mAh×2=10000mAh' 같은 합산·곱셈 표기는 용량 토큰으로 세지 않는다. '블루투스' 는 색이 아니다.
OPTION_COLOR_SYNONYMS = {
    "핑크": ("핑크", "분홍", "분홍색", "핑크색"),
    "화이트": ("화이트", "흰색", "하양", "하얀", "백색", "흰"),
    "퍼플": ("퍼플", "보라색", "보라"),
    "블랙": ("블랙", "검은색", "검정색", "검은", "검정"),
    "그레이": ("그레이", "회색", "쥐색"),
    "그린": ("그린", "초록색", "초록", "녹색"),
    "블루": ("블루", "파란색", "파랑", "파란", "청색"),
    "레드": ("레드", "빨간색", "빨강", "빨간", "적색"),
    "옐로": ("옐로우", "옐로", "노란색", "노랑", "노란", "황색"),
    "민트": ("민트색", "민트"),
    "베이지": ("베이지",),
    "브라운": ("브라운", "갈색", "밤색"),
    "실버": ("실버", "은색"),
    "네이비": ("네이비", "남색"),
    "카키": ("카키",),
    "오렌지": ("오렌지", "주황색", "주황"),
    "라임": ("라임", "연두색", "연두"),
    "스카이": ("하늘색",),
}
_OPTION_COLOR_MAP = {}
for _canon, _words in OPTION_COLOR_SYNONYMS.items():
    for _w in _words:
        _OPTION_COLOR_MAP.setdefault(_w, _canon)
OPTION_COLOR_RE = re.compile("|".join(re.escape(w) for w in sorted(_OPTION_COLOR_MAP, key=len, reverse=True)))
_OPTION_BG_WORDS = ("배경", "소품", "조명", "바탕", "테두리", "글자", "자막", "박스", "아이콘")
OPTION_CAPACITY_RE = re.compile(r"((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s?(mah|ml|gb|tb|겹|매|입|인치|cm|mm|l)(?![a-z0-9])", re.I)


def _option_scene_colors(text: str) -> set:
    """장면 설명 1개에서 옵션 색상 집합(정규화) — 배경·소품·조명 등 언급과 '블루투스' 는 뺀다."""
    out = set()
    s = str(text or "")
    for m in OPTION_COLOR_RE.finditer(s):
        w = m.group(0)
        if w == "블루" and s[m.end():m.end() + 2] == "투스":
            continue
        before = s[max(0, m.start() - 4):m.start()]
        after = s[m.end():m.end() + 4].strip()
        if any(k in before for k in _OPTION_BG_WORDS) or any(after.startswith(k) for k in _OPTION_BG_WORDS):
            continue
        out.add(_OPTION_COLOR_MAP[w])
    return out


_OPTION_CALC_CAP = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s?(?:mah|ml|gb|tb|겹|매|입|인치|cm|mm|l)"


def _option_calc_context(s: str, start: int, end: int) -> bool:
    """합산·곱셈 **표현식** 안의 용량 토큰인가(v1.3 — 토큰 추출 _ali_calc_context 와 같은 규칙).
    맞음: '5000mAh×2' · '5000mAh x2' · '5000mAh+5000mAh' · '5000mAh×2=10000mAh' · '5000mAh x2 = 10000mAh'
    아님: '10000mAh + 케이스' · '10000mAh + 22.5W' · '용량=10000mAh'"""
    s = str(s or "")
    after = s[end:end + 24]
    before = s[max(0, start - 32):start]
    if re.match(r"\s*[×*]\s*\d+", after) or re.match(r"\s*[xX]\s*\d+", after):
        return True
    if re.match(r"\s*\+\s*" + _OPTION_CALC_CAP + r"(?![a-z0-9])", after, re.I):
        return True
    if re.search(r"=\s*$", before) and re.search(r"[+×*]|[xX]\s*\d", before):
        return True
    if re.search(r"[+×*]\s*$", before) and re.search(_OPTION_CALC_CAP, before, re.I):
        return True
    return False


def _option_scene_capacities(text: str) -> set:
    """장면 설명 1개에서 용량·사이즈 토큰 집합 — 쉼표 숫자 정규화('10,000mAh' → '10000mah').
    2026-12-25 SHP v1.2: 합산·곱셈 문맥(×·*·+·x2) 토큰만 빼고, '=' 만으로는 빼지 않는다('용량=10000mAh' 는 용량이다)."""
    out = set()
    s = str(text or "")
    for m in OPTION_CAPACITY_RE.finditer(s):
        if _option_calc_context(s, m.start(), m.end()):
            continue
        out.add((m.group(1).replace(",", "") + m.group(2)).lower())
    return out


def _option_text_contradiction(verdict: dict) -> str:
    """⑨-b 장면 설명(scenes[].saw) 의 옵션 집합이 **장면마다 다르면** 사유 문자열(없으면 "")."""
    items = (verdict or {}).get("items") if isinstance(verdict, dict) else {}
    sm = items.get("item9b_scene_match") if isinstance(items, dict) else None
    sm = sm if isinstance(sm, dict) else {}
    scenes = [(i, str(s.get("saw") or "")) for i, s in enumerate((sm.get("scenes") or []), 1) if isinstance(s, dict)]
    colors = [(i, _option_scene_colors(t)) for i, t in scenes if _option_scene_colors(t)]
    if len({frozenset(c) for _i, c in colors}) >= 2:
        return "옵션 혼입 의심 — 장면마다 색상 옵션이 다름: " + " / ".join(f"#{i} {'·'.join(sorted(c))}" for i, c in colors[:6])
    caps = [(i, _option_scene_capacities(t)) for i, t in scenes if _option_scene_capacities(t)]
    if len({frozenset(c) for _i, c in caps}) >= 2:
        return "옵션 혼입 의심 — 장면마다 용량/사이즈가 다름: " + " / ".join(f"#{i} {'·'.join(sorted(c))}" for i, c in caps[:6])
    return ""


def _frame_verdict_backstop(verdict: dict, conf: dict | None = None) -> dict:
    """2026-12-24 FT — ⑱~⑳ 이 빠졌거나 pass 가 아니면 강제 반려(overall=fail)하고 사유(fatal_defects)를 남긴다.
    2026-12-25 SHP — 쇼핑 2채널(comma·commafinds)은 ⑨-b 장면 설명에 서로 다른 색상/용량이 나오는데 ⑳ 이 pass 인
    교차 모순도 자동 반려한다(예: '핑크 컬러'·'화이트/퍼플 컬러' 라고 스스로 적어 놓고 pass)."""
    if not isinstance(verdict, dict):
        return verdict
    items = verdict.get("items") if isinstance(verdict.get("items"), dict) else {}
    missing = [k for k in FRAME_QM_KEYS if not (isinstance(items.get(k), dict) and items[k].get("pass") is True)]
    if missing:
        verdict["overall"] = "fail"
        fatal = _fatal_list(verdict)
        for k in missing:
            if k not in fatal:
                fatal.append(k)
        verdict["fatal_defects"] = fatal
    elif conf is not None and str(conf.get("key") or "") in ("comma", "commafinds"):
        contra = _option_text_contradiction(verdict)
        if contra:
            verdict["overall"] = "fail"
            fatal = _fatal_list(verdict)
            if "option_contradiction" not in fatal:
                fatal.append("option_contradiction")
            verdict["fatal_defects"] = fatal
            verdict["option_contradiction"] = contra
    return verdict


def _cut_words(text: str, limit: int) -> str:
    """표시 필드 글자 수 상한 자르기 — 단어 중간에서 자르지 않고 어절 경계에서 자른다.
    t[:limit] 이 어절 경계(직전·직후가 공백)에서 끝나면 그대로 쓰고, 단어 중간이면 마지막 공백 앞까지 자른다."""
    t = str(text or "").strip()
    if len(t) <= limit:
        return t
    if t[limit - 1] == " " or t[limit] == " ":
        return t[:limit].strip()
    head = t[:limit]
    cut = head.rsplit(" ", 1)[0].strip() if " " in head else head
    return cut or head.strip()




def _gemini_key() -> str:
    key = _env("GEMINI_API_KEY_MARK") or _env("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY 없음")
    return key


def _gemini_upload_video(path: Path, key: str) -> str:
    size = path.stat().st_size
    start = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/upload/v1beta/files?key={key}",
        data=json.dumps({"file": {"display_name": path.name}}).encode(),
        headers={"X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
                 "X-Goog-Upload-Header-Content-Length": str(size),
                 "X-Goog-Upload-Header-Content-Type": "video/mp4",
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(start, timeout=120) as resp:
        upload_url = resp.headers["X-Goog-Upload-URL"]
    data = path.read_bytes()
    up = urllib.request.Request(upload_url, data=data, headers={
        "Content-Length": str(size), "X-Goog-Upload-Offset": "0",
        "X-Goog-Upload-Command": "upload, finalize",
    })
    with urllib.request.urlopen(up, timeout=600) as resp:
        fobj = json.loads(resp.read().decode("utf-8")).get("file") or {}
    name = fobj.get("name") or ""
    if not name:
        raise RuntimeError("Gemini 파일 업로드 응답에 name 없음")
    uri = fobj.get("uri") or ""
    state = fobj.get("state")
    for _ in range(90):
        if state == "ACTIVE" and uri:
            break
        if state == "FAILED":
            raise RuntimeError("Gemini 파일 처리 실패")
        time.sleep(2)
        with urllib.request.urlopen(f"https://generativelanguage.googleapis.com/v1beta/{name}?key={key}", timeout=60) as resp:
            f2 = json.loads(resp.read().decode("utf-8"))
        state = f2.get("state")
        uri = f2.get("uri") or uri
    if state != "ACTIVE":
        raise RuntimeError(f"Gemini 파일이 ACTIVE 되지 않음: state={state}")
    return uri


def _is_custom_shot(im: dict) -> bool:
    """custom 사진 판별 — 실제 custom 사진은 source='pool', custom=True, match='custom_ok'로 들어온다."""
    return (str((im or {}).get("source") or "").strip().lower() == "custom_source"
            or bool((im or {}).get("custom"))
            or str((im or {}).get("match") or "") == "custom_ok")


def _valid_images(images_meta) -> list:
    """meta.images 에서 실제 실사 사물 이미지(REAL_IMAGE_SOURCES·verified) 또는 대표/상품 제공 실사 컷(custom_source·custom_ok)을 센다."""
    return [row for row in (images_meta or [])
            if isinstance(row, dict)
            and ((str(row.get("source") or "").strip().lower() in REAL_IMAGE_SOURCES
                  and str(row.get("match") or "") == "verified")
                 or str(row.get("source") or "").strip().lower() == "custom_source"
                 or str(row.get("match") or "") == "custom_ok")]


# 2026-12-24 RV — 대표 수정 요청(revision_round>0) 재제작: 이전 대본 전달·프롬프트 최우선 규칙·마크 QM 반영 확인.
REVISION_QM_KEY = "revision_compliance"


def _revision_note_of(job: dict) -> str:
    """재제작 job 의 대표 수정 요청 원문 — revision_round>0 이고 요청이 비어 있지 않을 때만. 아니면 ''."""
    if int((job or {}).get("revision_round") or 0) <= 0:
        return ""
    return str((job or {}).get("revision_note") or (job or {}).get("comment") or "").strip()


def _script_snapshot(script: dict | None) -> dict:
    """mp4_reviews.meta.script_text — 다음 수정 재제작이 '이전 대본'으로 쓰는 제목·장면 자막/낭독 원문."""
    if not isinstance(script, dict):
        return {}
    scenes = []
    for sc in (script.get("scenes") or [])[:12]:
        if not isinstance(sc, dict):
            continue
        scenes.append({"text": str(sc.get("text") or "")[:200], "tts": str(sc.get("tts") or "")[:300]})
    title = str(script.get("title") or "")[:200]
    return {"title": title, "scenes": scenes} if (title or scenes) else {}


def _revision_script_block(job: dict) -> str:
    """대본 프롬프트 '최우선 규칙' 블록 — 이전 대본 원문 + 대표 수정 요청. 재제작이 아니면 ''."""
    if int((job or {}).get("revision_round") or 0) <= 0:
        return ""
    note = str(job.get("revision_note") or job.get("comment") or "").strip()
    prev = job.get("prev_script") if isinstance(job.get("prev_script"), dict) else {}
    raw_scenes = prev.get("scenes") if isinstance(prev.get("scenes"), list) else []
    scenes = [sc for sc in raw_scenes if isinstance(sc, dict)][:12]   # 저장 상한(_script_snapshot 12)과 같은 12
    if not note and not scenes:
        return ""
    lines = [
        "\n[최우선 규칙 — 대표 수정 요청을 반영한 재제작] 이 영상은 이미 결재에 올라간 영상을 대표가 수정 요청해 다시 만드는 것이다. "
        "아래 규칙이 이 프롬프트의 다른 모든 조건보다 우선한다."
    ]
    if note:
        lines.append(f"- 대표 수정 요청(원문): {note}")
    if prev.get("title"):
        lines.append(f"- 이전 대본 제목: {prev.get('title')}")
    for i, sc in enumerate(scenes, 1):
        lines.append(f"  {i}) 자막: {str(sc.get('text') or '').replace(chr(10), ' / ')} | 낭독: {str(sc.get('tts') or '')}")
    if scenes:
        lines.append("- 규칙: ① 대표 수정 요청에서 바꾸라고 한 문구·표현은 제목·자막(text)·낭독(tts) 모두에서 빠짐없이 고쳐 써라. "
                     "② 바꾸라고 한 옛 표현을 제목·자막·낭독 어디에도 남기지 마라. "
                     "③ 수정 요청에 없던 부분은 위 이전 대본의 주제·구성·흐름을 그대로 유지하라(맨땅에서 새로 쓰지 말 것). "
                     "④ 채널의 장면 수·글자 수 같은 형식 규칙은 지키되, 이 수정 요청 반영이 항상 먼저다.\n")
    else:
        lines.append("- 규칙: ① 대표 수정 요청에서 바꾸라고 한 문구·표현은 제목·자막(text)·낭독(tts) 모두에서 빠짐없이 고쳐 써라. "
                     "② 바꾸라고 한 옛 표현을 제목·자막·낭독 어디에도 남기지 마라. "
                     "③ 주제·핵심 소재는 유지하되 대표 수정 요청을 반영해 다시 써라. "
                     "④ 채널의 장면 수·글자 수 같은 형식 규칙은 지키되, 이 수정 요청 반영이 항상 먼저다.\n")
    return "\n".join(lines) + "\n"


def _revision_qm_block(note: str) -> str:
    """마크 QM 프롬프트에 붙이는 '대표 수정 요청 반영 확인'(revision_compliance) 블록 — 요청 원문 그대로 주입."""
    if not note:
        return ""
    return (
        "\n[필수 검수 — 대표 수정 요청 반영 확인 (revision_compliance) · 위 판정 규칙에 더해 이 항목도 반드시 pass 여야 overall=\"pass\" 이며, "
        "아래 키를 items 객체 안에 추가해 판정하세요]\n"
        f"대표 수정 요청 원문: \"{note}\"\n"
        "이 영상은 위 대표 수정 요청을 받고 다시 만든 재제작본이다. 실제 영상의 자막·TTS·화면에 위 수정 요청이 100% 반영되었는지"
        "(예: 바꾸라고 한 문구가 그대로 남아 있지 않은지) 직접 확인하라. 하나라도 미반영이거나 예전 표현이 그대로면 무조건 fail 처리하라. "
        "요청이 모두 반영되어 예전 표현이 사라졌으면 pass=true, evidence 에 반영된 장면과 문구를 반드시 적어라(evidence 가 비면 fail).\n"
        f"출력 JSON 의 items 안에 추가할 키: \"{REVISION_QM_KEY}\":{{\"pass\":true,\"evidence\":\"..\"}}\n"
    )


def _revision_verdict_backstop(verdict: dict, job: dict) -> dict:
    """재제작(revision_round>0·수정 요청 있음)인데 revision_compliance 가 빠졌거나 pass 가 아니거나 반영 근거(evidence)가 비면 강제 반려."""
    if not isinstance(verdict, dict) or not _revision_note_of(job):
        return verdict
    items = verdict.get("items") if isinstance(verdict.get("items"), dict) else {}
    got = items.get(REVISION_QM_KEY)
    ev = got.get("evidence") if isinstance(got, dict) else None
    ok = isinstance(got, dict) and got.get("pass") is True and isinstance(ev, str) and bool(ev.strip())
    if ok:
        return verdict
    verdict["overall"] = "fail"
    fatal = _fatal_list(verdict)
    if REVISION_QM_KEY not in fatal:
        fatal.append(REVISION_QM_KEY)
    verdict["fatal_defects"] = fatal
    return verdict


def _revision_ctx_clear(job: dict) -> dict:
    """신규 제작(revision_round=0) — 입력 job 에 남은 재제작 키(revision_round·revision_note·prev_script)를 제거한다."""
    for k in ("revision_round", "revision_note", "prev_script"):
        job.pop(k, None)
    return job


def _revision_ctx_set(job: dict, revision_round: int, revision_note: str, comment: str, prev_script: dict | None) -> dict:
    """재제작 컨텍스트를 job 에 싣는다 — 잔존 prev_script 는 먼저 제거하고, 유효한 이전 대본(dict·비어 있지 않음)이 있을 때만 세팅한다."""
    job["revision_round"] = int(revision_round or 0)
    job["revision_note"] = str(revision_note or comment or job.get("comment") or "").strip()
    job.pop("prev_script", None)
    if isinstance(prev_script, dict) and prev_script:
        job["prev_script"] = prev_script
    return job


def _audit_prompt(job: dict, conf: dict, script: dict, images_meta: list) -> str:
    """마크 검수 프롬프트 조립(LLM 호출 없음) — audit_video·selfcheck_qm_tone 공용."""
    images_meta = [im for im in (images_meta or []) if isinstance(im, dict)]
    valid_images = _valid_images(images_meta)
    narr = " ".join(f"({'%d' % i}) {s.get('tts') or s.get('text')}" for i, s in enumerate(script.get("scenes") or [], 1))
    scene_table = []
    for i, scene in enumerate(script.get("scenes") or []):
        img = images_meta[i] if i < len(images_meta) else {}
        chart = img.get("chart") if isinstance(img.get("chart"), dict) else {}
        chart_note = ""
        if chart:
            cparams = chart.get("parameters") or {}
            keys = ("fix_x", "fix_y", "fix_r", "heart_size", "inner_size", "turns", "band", "gap_per_turn", "r_start",
                    "rows", "pitch", "brick_h", "brick_w", "mortar", "zoom", "cut", "stage",
                    "line_x", "line_length", "radial_count", "shaft_length", "center_radius", "square_px", "grid",
                    "a_index", "b_index", "shadow_alpha", "bar_length", "bar_y_top", "bar_y_bottom",
                    "cols", "square", "line_w", "dot_r", "row_gap", "hatch_angle_deg", "hatch_gap", "band_x0", "band_x1",
                    "line_x0", "line_y0", "line_x1", "line_y1", "disc_r", "cut_half_deg", "r_in", "r_out", "span_deg",
                    "top_y", "gap", "hatch_len", "band_y0", "band_y1", "center_y_top", "x0", "x1")
            pv = ", ".join(f"{k}={cparams.get(k)}" for k in keys if k in cparams)
            chart_note = f" | 생성기록: {chart.get('type') or ''} ({pv}) · 정답: {str(chart.get('answer') or '')[:80]}"
        _exp = (scene.get('image_prompt') or img.get('prompt') or '')
        if _is_custom_shot(img):
            _exp = '실물 상품 실사 컷(아래 실제 장면 이미지 참조)'
        # 2026-12-24 N11 ⑨-b — 뉴스 카드 장면(자체 Pillow 요약 카드)의 '기대'칸은 image_prompt 가 아니라 카드(사실·출처)로 표시
        if isinstance(img.get("chart"), dict) and str((img.get("chart") or {}).get("type") or "") == "news_infographic":
            _cf = " / ".join(str(x) for x in (img.get("card_facts") or []) if str(x).strip())[:120]
            _exp = "카드(사실·출처): " + (_cf or "대본 요약") + ((" · " + str(img.get("credit") or "")) if img.get("credit") else "")
        _txt = (scene.get("text") or "").replace("\n", " / ")[:90]
        scene_table.append(f"{i+1}| 대본: {_txt} | 기대: {_exp[:120]} | 실제: {img.get('source') or ''} {img.get('credit') or ''} {img.get('desc') or ''}{chart_note}")
    sub_kw = (conf.get("script_rules") or {}).get("subscribe_keywords") or ["구독"]
    subscribe_label = str(sub_kw[0]).capitalize() if conf.get("english") else str(sub_kw[0])
    recent_chart_types = ", ".join(str(x) for x in (job.get("recent_chart_types") or []) if str(x).strip()) or "없음"
    prompt = channel_audit_template(conf.get("key") or "").format(
        channel_name=conf["name"], title=script.get("title") or job.get("topic") or "",
        min_s=conf["min_s"], max_s=conf["max_s"], target=conf["target"], script=narr[:1600],
        images_note=f"{len(valid_images)}장 / {len(images_meta)}장 (검증 통과 {len(valid_images)}장)",
        scene_table="\n".join(scene_table[:8]),
        qm_tone=conf.get("qm_tone") or "",
        subscribe_label=subscribe_label,
        recent_chart_types=recent_chart_types,
    )
    if any(_is_custom_shot(im) for im in images_meta):
        prompt += ("\n\n[우선 규칙 — 상품 실사 컷(custom_source) 영상] 이 영상의 장면 사진은 소싱한 실물 상품의 상세 실사 컷을 순서대로 쓴 것이다. "
                   "아래 규칙을 ⑨·⑨-b·⑩ 판정에 우선 적용한다: ① 각 장면 대본이 그 상품의 특징·스펙·구성·사용법을 설명하고 화면에 그 상품이 보이면 ⑨·⑨-b 통과. "
                   "② 같은 상품의 다른 각도·구성 컷이라 배경이 비슷하거나 반복돼도 정상이다(반복 지적 금지). "
                   "③ 사진에 없는 야외·건조장·계절 배경이 안 보인다는 이유로 실패 처리하지 마라. "
                   "④ 장면 표의 '기대 이미지'가 아니라 실제 장면 이미지와 대본 내용이 같은 상품을 말하는지만 확인하라. "
                   "⑤ 장면 사진은 상품 전체가 잘리지 않도록 비율 유지 축소(pad_full)한 상품이 흐린 배경·여백 위 중앙에 통째로 배치된 구성이다. 상품 일부가 잘렸거나 확대 크롭된 경우에만 ⑩ fail 로 판단하라.\n")
    prompt += QM_FRAME_BLOCK          # 2026-12-24 FT — 마크 QM ⑱~⑳ (깨진 글자·잘림/겹침·옵션 일치)
    if job.get("news_issue"):
        prompt += QM_NEWS_BLOCK       # 2026-12-24 N3 — 뉴스 2채널 QM ㉑~㉓ (news_issue 한정)
    prompt += _revision_qm_block(_revision_note_of(job))   # 2026-12-24 RV — 수정 재제작 반영 확인(요청 원문 주입)
    return prompt


def _scene_still_b64(path: Path, max_side: int = 720) -> str:   # 2026-12-25 C3V(v1.1) — 480→720: 축소 스틸의 작은 글자 판독성
    """장면 스틸 리사이즈 JPEG base64 — QM 에 실제 장면 이미지를 함께 보여 준다."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            im = im.convert("RGB")
            im.thumbnail((max_side, max_side), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=70)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001
        return ""


def audit_video(path: Path, job: dict, conf: dict, script: dict, duration: float | None = None) -> dict:
    """마크(Gemini) 1차 시청각 검수 → {overall, summary, items, model, fatal_defects, raw}.

    2026-12-19(#7e8f050f · #56509): meta.images 에 실사 사물 이미지(REAL_IMAGE_SOURCES)가 하나도 없으면
    Gemini 를 부르지 않고 사전 불합격한다 — 배경 그라데이션·자막만 있는 영상은 무조건 반려.
    """
    images_meta = [im for im in (job.get("images_meta") or []) if isinstance(im, dict)]
    valid_images = _valid_images(images_meta)
    if not valid_images:
        sources = [str(im.get("source") or "none") for im in images_meta]
        log("WARN", f"마크 검수 생략 — 실사 사물 이미지 0장 (소스 {sources}) → 무조건 반려")
        return {
            "overall": "fail",
            "summary": "장면에 실사 사물 이미지가 하나도 없어(배경·그라데이션만) 검수 없이 반려합니다.",
            "items": {"item9_visual_objects": {"pass": False, "evidence": "images_meta 에 실사 사진 소스 0장"}},
            "fatal_defects": ["no_scene_images"],
            "model": "code:no_scene_images",
            "duration_probe": round(duration or 0, 2),
            "raw": "",
        }
    key = _gemini_key()
    prompt = _audit_prompt(job, conf, script, images_meta)
    last_err = ""
    still_parts: list = []
    still_b64 = 0
    for i, im in enumerate(images_meta):
        still = _scene_still_b64(Path(str(im.get("path") or "")))
        if still:
            still_parts.append({"text": f"실제 장면 이미지(scene_{i + 1:02d}):"})
            still_parts.append({"inline_data": {"mime_type": "image/jpeg", "data": still}})
            still_b64 += len(still)
    # 2027-01-02 VIDOPT P6 — 작은 mp4 는 Files API 업로드·ACTIVE 폴링 생략, inline_data 로 바로 검수(기본 OFF)
    try:
        inline_mb = float(_env("AUDIT_INLINE_MAX_MB") or 0)
    except ValueError:
        inline_mb = 0.0
    size = path.stat().st_size if path.exists() else 0
    parts: list = []
    if inline_mb > 0 and 0 < size <= inline_mb * 1024 * 1024:
        req_est = int(size * 4 / 3) + 400 + still_b64 + len(prompt.encode("utf-8"))
        if req_est <= AUDIT_INLINE_MAX_BYTES:
            try:
                v_b64 = base64.b64encode(path.read_bytes()).decode("ascii")
            except Exception as error:  # noqa: BLE001
                log("WARN", f"마크 검수 inline 읽기 실패 {path.name}: {type(error).__name__}: {str(error)[:120]}")
                v_b64 = ""
            if v_b64:
                parts = [{"inline_data": {"mime_type": "video/mp4", "data": v_b64}}] + still_parts + [{"text": prompt}]
                log("INFO", f"마크 검수 inline 전송 {path.name} · mp4 {size / 1048576:.2f}MB · 요청≈{req_est / 1048576:.1f}MB")
    if not parts:        # 현행 경로 — Files API 업로드 후 file_data
        uri = _gemini_upload_video(path, key)
        parts = [{"file_data": {"mime_type": "video/mp4", "file_uri": uri}}] + still_parts + [{"text": prompt}]

    try:
        deadline_s = float(_env("AUDIT_DEADLINE_S") or 0)
    except ValueError:
        deadline_s = 0.0
    t_audit = time.monotonic()
    for model in GEMINI_VIDEO_MODELS:
        timeout = 420
        if deadline_s > 0:
            remain = deadline_s - (time.monotonic() - t_audit)
            if remain < 10:
                last_err = (last_err + " · " if last_err else "") + f"검수 전체 상한 {deadline_s:.0f}초 도달 — 모델 폴백 중단"
                log("WARN", f"마크 검수 상한 도달 {path.name} · {deadline_s:.0f}초 — 모델 폴백 중단 · {last_err[:140]}")
                break
            timeout = min(420.0, remain)
        body = json.dumps({
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 4096},
        }).encode()
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
            data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            txt = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
            m = re.search(r"\{.*\}", txt, re.S)
            verdict = json.loads(m.group(0)) if m else None
            if not isinstance(verdict, dict) or "overall" not in verdict:
                last_err = "JSON 판정 없음: " + txt[:200]
                continue
            overall = "pass" if str(verdict.get("overall", "")).lower() == "pass" else "fail"
            # ①~⑧ 중 하나라도 pass 아니면 강제 fail
            items = verdict.get("items") or {}
            if overall == "pass":
                for k, v in items.items():
                    if isinstance(v, dict) and v.get("pass") is False:
                        overall = "fail"
                        verdict.setdefault("fatal_defects", []).append(k)
            verdict["overall"] = overall
            if _comma_conf(conf):
                verdict = _comma_verdict_backstop(verdict, conf)
            verdict = _frame_verdict_backstop(verdict, conf)    # 2026-12-24 FT ⑱~⑳ 백스톱 · 2026-12-25 SHP 쇼핑 2채널 옵션 교차 모순
            if job.get("news_issue"):
                verdict = _news_verdict_backstop(verdict)       # 2026-12-24 N3 · FN — 뉴스 2채널 ㉑~㉔ 백스톱
            verdict = _revision_verdict_backstop(verdict, job)  # 2026-12-24 RV — 수정 요청 반영 확인(누락·fail → 자동 반려)
            verdict["summary"] = str(verdict.get("summary") or "")[:600]
            verdict["model"] = model
            verdict["duration_probe"] = round(duration or 0, 2)
            return verdict
        except urllib.error.HTTPError as error:
            detail = error.read(200).decode("utf-8", "replace")
            last_err = f"{model}: HTTP {error.code} {detail[:120]}"
            log("WARN", f"마크 검수 {last_err}")
            if error.code in (429, 403):
                continue
            continue
        except Exception as error:  # noqa: BLE001
            last_err = f"{model}: {str(error)[:160]}"
            log("WARN", f"마크 검수 오류 {last_err}")
            continue
    raise RuntimeError("마크 검수 실패 — " + last_err[:260])


# ====================================================================== mp4_reviews insert
# #mp4 카드 슬롯 표기는 좁은 칸에 맞춘 짧은 약칭 — `HH:MM 눈깜빡` (2026-12-22 대표님 지시)
# 2026-12-22 18:15: 약칭 맵은 mw_channel_config.CHANNEL_SHORT_NAME 한곳에서 관리(시간표·dyn 슬롯과 공용)
SLOT_CHANNEL_SHORT = CHANNEL_SHORT_NAME


def slot_card_title(job: dict, conf: dict | None = None) -> str:
    """mp4_reviews.meta.slot_title — `HH:MM 채널약칭` (예: `03:00 눈깜빡`)."""
    sm = job.get("slot_start_min")
    if sm in (None, ""):
        m = re.search(r"-(\d{2})(\d{2})$", str(job.get("slot_key") or ""))
        sm = (int(m.group(1)) * 60 + int(m.group(2))) if m else None
    try:
        clock = f"{int(sm) // 60:02d}:{int(sm) % 60:02d}"
    except (TypeError, ValueError):
        return str(job.get("slot_title") or "")
    key = str(job.get("channel") or (conf or {}).get("key") or "")
    name = SLOT_CHANNEL_SHORT.get(key) or str(job.get("channel_name") or (conf or {}).get("name") or "").strip()
    return f"{clock} {name}" if name else str(job.get("slot_title") or "")


def register_pending_slot(db, review_id: str, job: dict, conf: dict | None = None) -> dict:
    """MP4 검수 통과(mp4_reviews pending 적재) → public.schedule_plan 에 짧은 채널명 대기 슬롯 등록.

    2026-12-22 대표님 확정 — 이슈(news) 등 사전 슬롯 없이 pending 으로 올라온 영상을
    주간시간표에 바로 보이게 한다(`mp4-wait-<review8>` · 제목=짧은 채널명 · category='업로드').
    · 같은 review_id 로 만든 대기 슬롯이 이미 있으면 다시 만들지 않는다(slot_key·mp4_review_id).
    · 긴급(emg-*)·당일 계획(plan-*) 1회성 슬롯이 켜져 있으면 그 슬롯이 곧 이 영상의 자리라 중복 등록하지 않는다.
    · 실패해도 제작·검수·결재 흐름은 깨지지 않는다(호출부에서 try/except + WARN).
    """
    rid = str(review_id or "").strip()
    if not rid:
        return {"skipped": "no_review_id"}
    wait_key = "mp4-wait-" + rid[:8]
    ch_key = str((conf or {}).get("key") or job.get("channel") or "")
    src_slot = str(job.get("slot_key") or "")
    # ① 이 리뷰에 이미 연결된 슬롯(slot_key 또는 detail.mp4_review_id) → 중복 방지
    exists = _one(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                      "select slot_key, enabled from public.schedule_plan "
                      f"where slot_key = {lit(wait_key)} or detail->>'mp4_review_id' = {lit(rid)} limit 1) t")
    if exists:
        return {"skipped": "exists", "slot_key": exists.get("slot_key") or wait_key}
    # ② 긴급(emg-*)·당일 계획(plan-*) 1회성 슬롯이 이미 켜져 있으면 그 슬롯이 이 영상의 자리다
    #    2026-12-24 N7 — 뮤즈 뉴스 제작 슬롯(muse-news-*)은 예외: 검수 통과 시 mp4-wait-<rid8> 대기 슬롯을 만든다.
    if src_slot and not src_slot.startswith("mp4-wait-") and not src_slot.startswith("muse-news-"):
        src_row = _one(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from ("
                            "select slot_key, enabled, once_date from public.schedule_plan "
                            f"where slot_key = {lit(src_slot)} limit 1) t")
        if src_row and src_row.get("enabled") and src_row.get("once_date") is not None:
            return {"skipped": "source_slot", "slot_key": src_slot}
    now = datetime.now(KST)
    mins = now.hour * 60 + now.minute
    title = short_name(ch_key)
    detail = {"role": "mp4_pending", "mp4_review_id": rid, "channel": ch_key,
              "source_task_id": str(job.get("task_id") or ""), "source_slot_key": src_slot,
              "run_date": str(job.get("run_date") or ""), "note": "검수 통과 — 업로드·승인 대기"}
    db.q(
        "insert into public.schedule_plan (slot_key, kind, layer, weekdays, start_min, end_min, title, detail, "
        "category, assignee, action_name, grace_min, judged, sort_order, enabled, once_date, skip_dates) values ("
        + lit(wait_key) + ", 'slot', 'work', '{" + str(now.isoweekday()) + "}', " + str(mins) + ", " + str(mins) + ", "
        + lit(title[:150]) + ", " + _jsonb(detail) + ", '업로드', '—', '', 0, false, 53, true, "
        + lit(now.date().isoformat()) + "::date, '{}') on conflict (slot_key) do nothing"
    )
    return {"slot_key": wait_key, "title": title, "start_min": mins, "once_date": now.date().isoformat()}


def _meeting_record(meeting: dict) -> dict:
    """2026-12-29 SF-2: 제작회의(쇼핑 대본·훅·사진·시즌 판정 포함) 기록 — mp4_reviews.meta.meeting · schedule_runs.evidence.gate 공용."""
    m = meeting if isinstance(meeting, dict) else {}
    chk = m.get("checks") if isinstance(m.get("checks"), dict) else {}
    sf = chk.get("season_fit") if isinstance(chk.get("season_fit"), dict) else None
    out = {"result": str(m.get("result") or ""), "model": str(m.get("model") or ""),
           "stage": str(m.get("stage") or ""), "checked_at": str(m.get("checked_at") or ""),
           "reasons": [str(r)[:200] for r in (m.get("reasons") or [])][:5],
           "checks": {k: (v.get("pass") is True) for k, v in chk.items() if isinstance(v, dict) and "pass" in v}}
    if sf is not None:
        out["season_fit"] = {"pass": sf.get("pass") is True, "reason": str(sf.get("reason") or "")[:200]}
    return out


def insert_review(db, *, video_id: str, job: dict, conf: dict, title: str, mp4: Path,
                  video_url: str, verdict: dict, duration: float, sha: str,
                  revision_round: int = 0, parent_id: str = "", revision_note: str = "",
                  source: str = "", thumb_url: str = "", script: dict | None = None) -> str:
    """Insert new mp4_reviews row and clean up parent revision if needed.
    
    For revisions (parent_id exists):
    1. Update schedule_runs.evidence.mp4_review_id to point to new revision
    2. Delete parent's storage files and local files
    3. Mark parent as 'discarded'
    """
    meta = {
        "video_id": video_id, "script": job.get("script_meta") or {},
        "script_text": _script_snapshot(script),   # 2026-12-24 RV — 다음 수정 재제작에 넘길 이전 대본 원문(제목·자막·낭독)
        "topic": job.get("topic") or "", "memo": job.get("memo") or "", "link": job.get("link") or "",
        "task_id": job.get("task_id") or "", "slot_title": slot_card_title(job, conf),
        "publish_track": str(job.get("publish_track") or ""),
        "chart_type": str(job.get("chart_type") or ""),   # 2026-12-22: 눈깜빡 착시 종류 교차 편 중복 검사용
        "format_version": FORMAT_VERSION,
        "guidance_version": int(job.get("guidance_version") or 0),   # 2026-12-23: 대본에 주입한 채널 지침 버전(0=없음)
        "guidance_injected": bool(job.get("guidance_injected")),   # 2026-12-29 GL-2: 대본 프롬프트에 지침 문자열이 실제로 들어갔는가
        "meeting_guidance_injected": bool(job.get("meeting_guidance_injected")),   # 2026-12-29 GL-2(v1.1): 쇼핑 제작회의(shop_script_fit_check)에 meeting 지침이 실제로 들어갔는가
        "news_issue": bool(job.get("news_issue")),   # 2026-12-24 N7 — 뉴스 경로(고정댓글 LLM 금지·템플릿 고정 판별)
        "news_source": ({"name": str(job.get("news_source_name") or ""), "date": str(job.get("news_source_date") or ""),
                         "url": str(job.get("article_url") or "")} if job.get("news_issue") else {}),
        "bgm": job.get("bgm_used") or "", "lufs": conf.get("lufs"),
        "images": [
            {"scene": r.get("scene"), "source": r.get("source"), "credit": str(r.get("credit") or "")[:120],
             "prompt": str(r.get("prompt") or "")[:160]}
            for r in (job.get("images_meta") or []) if isinstance(r, dict)
        ],
    }
    _mt = job.get("meeting") if isinstance(job.get("meeting"), dict) else {}
    if _mt:   # 2026-12-29 SF-2: 제작회의(쇼핑 대본 판정 포함) 결과를 meta.meeting 에 남긴다 — season_fit 포함
        meta["meeting"] = _meeting_record(_mt)
    _cab = cabinet_meta(job)
    if _cab:
        meta["cabinet"] = _cab
    # 2026-12-25 C3V — 카드 3채널(등대·벡터·오늘의 한 장) 수정 재제작이 원 대본을 되살릴 수 있게 뮤즈 대본(prepared)을 함께 저장
    if isinstance(job.get("muse_prepared"), dict) and job.get("muse_prepared"):
        meta["muse_prepared"] = job["muse_prepared"]
    if isinstance(job.get("cardnews_prepared"), dict) and job.get("cardnews_prepared"):
        meta["cardnews_prepared"] = job["cardnews_prepared"]
    if conf.get("key") in COMMA_FORMAT_CHANNELS:
        meta["comma_format"] = {"style": "comma", "scenes": 4, "pitch": conf.get("pitch") or ""}
    # 2026-12-30 OPT-2: 뉴스 3채널(등대·벡터·한장)은 topic_key·url_hash 를 채워 부분 인덱스(중복 확인 1방)를 탄다
    _news_ch = str(conf.get("key") or "") in ("lighthouse", "vector", "gakkeum")
    _topic_key = _url_hash = None
    if _news_ch:
        try:
            from mw_news_topics_db import topic_key_of as _nk, url_hash_of as _nu
            _topic_key = _nk(str(job.get("topic") or title or "")) or None
            _url_hash = _nu(str(job.get("article_url") or "")) or None
        except Exception:  # noqa: BLE001 — 키 계산 실패가 리뷰 등록을 막지 않는다
            _topic_key = _url_hash = None
    sql = f"""
    insert into public.mp4_reviews
      (id, channel, channel_name, title, file_path, video_url, thumb_url, duration_sec, size_bytes, file_hash,
       status, mark_overall, mark_summary, mark_result, mark_model, slot_key, run_date, source,
       revision_round, parent_id, revision_note, meta, topic_key, url_hash)
    values (
      {lit(video_id)}::uuid, {lit(conf['key'])}, {lit(conf['name'])}, {lit(title[:190])},
      {lit(str(mp4))}, {lit(video_url)}, {lit(thumb_url or '')}, {round(float(duration), 2)}, {int(mp4.stat().st_size)},
      {lit(sha)}, 'pending', {lit(verdict.get('overall') or 'fail')},
      {lit(verdict.get('summary') or '')}, {_jsonb(verdict)},
      {lit(verdict.get('model') or '')}, {lit(job.get('slot_key') or '')},
      {(lit(job.get('run_date')) + '::date') if job.get('run_date') else 'null'},
      {lit(source or job.get('source') or '')}, {int(revision_round or 0)},
      {(lit(parent_id) + '::uuid') if parent_id else 'null'}, {lit(revision_note or '')},
      {_jsonb(meta)},
      {lit(_topic_key) if _topic_key else 'null'}, {lit(_url_hash) if _url_hash else 'null'}
    )
    returning id::text as id
    """
    data = db.q(sql)
    if isinstance(data, list) and data:
        # Clean up parent revision if this is a new revision
        if parent_id:
            try:
                # 1. Update schedule_runs to point to new revision
                db.q(f"""
                update public.schedule_runs
                   set evidence = jsonb_set(
                     coalesce(evidence, '{{}}'::jsonb),
                     '{{mp4_review_id}}',
                     to_jsonb({lit(video_id)}::text)
                   )
                 where evidence->>'mp4_review_id' = {lit(parent_id)}
                """)
            
                # 2. Delete parent's storage files (mp4·썸네일)
                parent = _one(db, "select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from (select video_url, thumb_url, file_path from public.mp4_reviews where id = " + lit(parent_id) + "::uuid limit 1) t")
                if parent:
                    try:
                        for url in [parent.get("video_url"), parent.get("thumb_url")]:
                            if url and "storage/v1/object/" in url:
                                rest = url.split("storage/v1/object/", 1)[1].split("?", 1)[0]
                                parts = [p for p in rest.split("/") if p]
                                key = "/".join(parts[2:]) if len(parts) >= 3 else "/".join(parts[1:])
                                if key:
                                    delete_from_storage(key)
                        fp = str(parent.get("file_path") or "")
                        if fp:
                            base = Path(fp)
                            for local_file in (base, base.with_suffix(".srt"), base.with_suffix(".jpg")):
                                try:
                                    if local_file.is_file():
                                        local_file.unlink()
                                except OSError as err:
                                    log("WARN", f"로컬 원본 삭제 실패 {local_file.name}: {str(err)[:120]}")
                    except Exception as clean_err:
                        log("ERROR", f"원본 파일 정리 실패 {parent_id[:8]}: {str(clean_err)[:200]}")
            
                # 3. Mark parent as discarded
                db.q(f"update public.mp4_reviews set status = 'discarded' where id = {lit(parent_id)}::uuid")

                # 4. 부모 리뷰의 검수 통과 대기 슬롯(mp4-wait-<parent8>)이 남아 있으면 비운다 (2026-12-22)
                db.q(f"update public.schedule_plan set enabled = false, updated_at = now() "
                     f"where slot_key = {lit('mp4-wait-' + parent_id[:8])} and enabled")
            
                log("INFO", f"Cleaned up parent revision {parent_id[:8]} → {video_id[:8]}")
            except Exception as error:
                log("ERROR", f"Failed to clean up parent revision {parent_id[:8]}: {str(error)[:200]}")

        # 2026-12-22: 검수 통과(pending) → 주간시간표에 짧은 채널명 대기 슬롯 자동 등록
        _rid = str(data[0].get("id") or video_id)
        try:
            reg = register_pending_slot(db, _rid, job, conf)
            log("INFO", f"A1 검수 통과 대기 슬롯 {reg.get('slot_key') or '-'} ({reg.get('skipped') or 'registered'}) — {_rid[:8]}")
        except Exception as reg_err:  # noqa: BLE001 - 슬롯 등록 실패가 검수·결재 흐름을 막지 않는다
            log("WARN", f"검수 통과 대기 슬롯 등록 실패 {_rid[:8]}: {str(reg_err)[:160]}")

        return _rid
    return video_id


# ====================================================================== 제작 1편
def _meeting_alert(db, text: str) -> None:
    """제작회의 차단을 사내 메신저에 루다 명의 1줄로 남긴다."""
    try:
        from mw_messages import insert_reply
        insert_reply(db, "ruda", text[:3500], None)
    except Exception as error:  # noqa: BLE001 - 알림 저장 실패가 차단 기록을 막지 않는다
        log("WARN", f"제작회의 차단 알림 저장 실패: {str(error)[:120]}")


def cabinet_meta(job: dict) -> dict:
    """캐비넷 상품 job → mp4_reviews.meta.cabinet 스냅샷(P5 폐기·재제작이 읽는다)."""
    pid = str((job or {}).get("cabinet_page_id") or "").strip()
    if not pid:
        return {}
    return {"page_id": pid, "channel": job.get("channel"),
            "title": job.get("topic") or "", "price": job.get("price"), "cost": job.get("cost"),
            "hook": job.get("hook") or "", "used_at": job.get("cabinet_used_at") or "",
            "detail": {k: job.get(k) for k in (
                "images", "image_kind", "pre_images", "product_info", "cost", "price", "hook",
                "valid_until", "shorts_type", "shipping_fee", "delivery_days", "origin",
                "sourcing_evidence", "margin_rate", "memo", "link", "topic", "cabinet_page_id",
                "commerce_mode", "cabinet_edit_retry")
                if job.get(k) not in (None, "", [])}}


def _reject_cabinet_job(job: dict, reason: str) -> None:
    """캐비넷 상품 결함 확정 → 노션 상태 '탈락'(실패해도 예외 없이 WARN)."""
    pid = str((job or {}).get("cabinet_page_id") or "").strip()
    if not pid:
        return
    try:
        from mw_cabinet import mark_rejected
        mark_rejected(pid, str(reason or "").strip()[:2000])
    except Exception as error:  # noqa: BLE001
        log("WARN", f"캐비넷 탈락 표시 실패 {pid}: {str(error)[:140]}")


def _cabinet_edit_retry_or_reject(job: dict, reason: str) -> bool:
    """True=첫 편집 문제(재제작 예약용) / False=상품 없음 또는 반복 차단(이미 탈락 처리)."""
    if not str((job or {}).get("cabinet_page_id") or "").strip():
        return False
    retry = int((job or {}).get("cabinet_edit_retry") or 0)
    if retry == 0:
        return True
    _reject_cabinet_job(job, "반복 편집 차단 — " + str(reason or ""))
    return False


def _reserve_cabinet_edit_retry(db, job: dict, slot_key: str = "") -> dict:
    """첫 편집 문제 → 같은 상품 재제작 1회성 슬롯 예약(P5 _place_cabinet_replace 지연 위임)."""
    try:
        from mw_a1_followup import _place_cabinet_replace
        return _place_cabinet_replace(
            db,
            {"slot_key": slot_key or str(job.get("slot_key") or ""), "review_id": "",
             "channel": str(job.get("channel") or "")},
            cab=cabinet_meta(job), mode="same", edit_retry=1)
    except Exception as error:  # noqa: BLE001 - P5 적용 전에는 없음 → WARN만
        log("WARN", f"캐비넷 편집 재제작 슬롯 예약 건너뜀: {type(error).__name__}: {str(error)[:140]}")
        return {"mode": "error", "error": str(error)[:200]}


def produce_video(db, job: dict, *, revision_round: int = 0, parent_id: str = "",
                  revision_note: str = "", comment: str = "", extra_hint: str = "",
                  bypass_meeting: bool = False, meeting: dict | None = None,
                  prev_script: dict | None = None, flow_resume: dict | None = None) -> dict:
    """job 1건 → [제작회의 게이트] → 대본 → 렌더 → Storage → 마크 검수 → (pass) mp4_reviews pending.

    2026-12-19(#56661): 렌더링 전에 제작회의 게이트(mw_a1_meeting)를 거친다 — 기준 미달이면
    {"ok": False, "reason": "meeting_blocked", "meeting": {...}} 로 렌더 없이 돌아간다.
    수정 요청(revision_round>0)·bypass_meeting 은 이미 통과한 소재의 재제작이라 게이트를 생략한다.
    2027-01-02 FLOW: flow_resume(snapshot) 재진입 — 저장 대본·이미지로 LLM 재호출 0 · 같은 video_id ·
      클립 씬은 fr['clips'] 의 pass(ai) 클립만 script.scenes[i]['clip'] 으로 넣는다.
    """
    conf = _channel(job.get("channel") or "vector")
    channel_name = job.get("channel_name") or conf["name"]
    job = {**job, "channel": conf["key"], "channel_name": channel_name, "comment": comment or job.get("comment") or ""}
    fr = flow_resume if isinstance(flow_resume, dict) else None
    fr_snap = fr.get("snapshot") if isinstance((fr or {}).get("snapshot"), dict) else None
    if fr_snap:
        job = {**fr_snap.get("job", {}), **{k: v for k, v in job.items() if v not in (None, "", [], {})}}
        job["flow_resume"] = True
        job["channel"] = conf["key"]
        job["channel_name"] = channel_name
        bypass_meeting = True
    if fr_snap is None and int(revision_round or 0) > 0:   # 2026-12-24 RV — 수정 재제작 컨텍스트를 job 에 실어 대본 프롬프트·마크 QM 이 함께 쓴다
        _revision_ctx_set(job, revision_round, revision_note, comment, prev_script)
    elif fr_snap is None:   # 2026-12-24 RV — 신규 제작: 입력 job 에 남은 재제작 키가 있으면 제거(프롬프트·QM 무변경 보장)
        _revision_ctx_clear(job)
    topic = job.get("topic") or job.get("title") or job.get("slot_title") or "새 영상"

    # 2026-12-22: 캐비넷 상품은 제작 시작 시점에 '사용완료' 표시(실패 시 0.5초 간격 1회 재시도, 둘 다 실패면 WARN만)
    pid = str(job.get("cabinet_page_id") or "").strip()
    if pid and int(revision_round or 0) == 0 and fr_snap is None:
        last_err = None
        for _try in range(2):
            try:
                from mw_cabinet import mark_used
                mark_used(pid)
                job["cabinet_used_at"] = datetime.now(KST).isoformat(timespec="seconds")
                last_err = None
                break
            except Exception as error:  # noqa: BLE001
                last_err = error
                time.sleep(0.5)
        if last_err is not None:
            log("WARN", f"캐비넷 사용완료 표시 실패(재시도 포함) {pid}: {str(last_err)[:140]}")

    video_id = str(fr_snap.get("video_id") or uuid.uuid4()) if fr_snap else str(uuid.uuid4())
    if conf["key"] == "nyunkkambbak":
        try:  # 2026-12-21: 착시 종류를 대본보다 먼저 확정(대본·3컷 결과 화면이 같은 체험을 가리키게)
            # 2026-12-24: 교차 편 중복 금지 — 전체 공개 이력에서 쓴 chart_type 은 빼고 고른다(활성 15종, 전 종 소진 시 LRU 순환, 수정 재제작은 기존대로)
            from mw_pillow_chart import pick_chart
            _recent_ct = _recent_chart_types(db) if int(revision_round or 0) == 0 else []
            if not job.get("chart_type"):
                _bs = hashlib.sha1(f"{job.get('slot_key')}-{job.get('run_date')}-{video_id}".encode("utf-8")).hexdigest()[:8]
                job["chart_type"] = pick_chart(topic, str(job.get("memo") or ""), seed=int(_bs, 16) % 1_000_000,
                                               exclude=_recent_ct)
            # 2026-12-24: 전 종 소진 뒤 LRU 재사용 1종만 게이트(제작회의 ②-c·QM ⑨-b) 목록에서 빼고 넘긴다
            _gate_ct, _reused = _chart_gate_context(_recent_ct, job.get("chart_type"))
            job["chart_reuse"] = _reused
            job["recent_chart_types"] = _gate_ct
            log("INFO", f"A1 착시 종류 {job['chart_type']} · {video_id[:8]} ({'LRU 재사용' if _reused else '사용 이력 제외'} {', '.join(_gate_ct) or '없음'})")
        except Exception as error:  # noqa: BLE001
            log("WARN", f"A1 착시 종류 선정 실패 {video_id[:8]}: {str(error)[:120]}")

    # ---- 제작회의 게이트 (2026-12-19, 대표님 지시 #56661) — 렌더·대본·이미지 소싱 전에 차단 ----
    # 2026-12-24 N7 — 뉴스 인계는 1차 제작회의 통과 기록(job["meeting"])을 그대로 써서 2차 회의를 생략한다.
    if meeting is None and (job.get("news_issue") or str(conf.get("key") or "") == "gakkeum") and isinstance(job.get("meeting"), dict) and job["meeting"].get("result") == "pass":
        meeting = job["meeting"]
    if meeting is None and not bypass_meeting and int(revision_round or 0) == 0:
        try:
            from mw_a1_meeting import run_production_meeting
            meeting = run_production_meeting(db, job, conf)
        except Exception as error:  # noqa: BLE001 - 게이트 오류는 보수적 차단
            log("WARN", f"제작회의 게이트 오류: {type(error).__name__}: {str(error)[:160]}")
            meeting = {"result": "blocked", "checks": {},
                       "reasons": [f"제작회의 판정 오류 — 보수적 차단: {type(error).__name__}: {str(error)[:160]}"],
                       "model": "error", "stage": "error"}
        if meeting.get("result") != "pass":
            log("INFO", f"A1 제작 차단(제작회의) · {conf['name']} · {topic[:50]} — "
                        f"{'; '.join(str(r) for r in (meeting.get('reasons') or []))[:160]}")
            _unavail = (str(meeting.get("model") or "") == "unavailable" or str(meeting.get("stage") or "") == "error")
            return {"ok": False, "reason": "meeting_blocked", "meeting": meeting, "job": job,
                    "channel": conf["key"], "topic": topic,
                    "failure_class": "transient" if _unavail else "deterministic",
                    "fail_cause": "meeting_unavailable" if _unavail else "meeting_blocked"}
        job["meeting"] = meeting
        log("INFO", f"제작회의 통과 · {conf['name']} · {topic[:50]} ({meeting.get('model')})")

    log("INFO", f"A1 제작 시작 {video_id[:8]} · {conf['name']} · {topic[:50]} (수정 {revision_round}차)")

    # 2026-12-19: 대표님 제공/편집 실사 컷(custom_sources)이 있으면 자동 소싱 대신 그 사진을 그대로 쓴다.
    custom_pre = [str(p).strip() for p in (job.get("pre_images") or []) if str(p or "").strip()]
    custom_pre = [p for p in custom_pre if Path(p).is_file()]
    # 2026-12-22: 캐비넷 상품은 같은 상품 스튜디오 컷이라 중복 제거를 통째로 건너뛴다. 일반은 임계값 <4 + 최소 2장 유지.
    if len(custom_pre) > 1 and not str(job.get("cabinet_page_id") or "").strip():
        try:
            from PIL import Image

            def _pre_hash(path):
                with Image.open(path) as _im:
                    _px = list(_im.convert("L").resize((16, 16)).getdata())
                _avg = sum(_px) / max(1, len(_px))
                return [1 if v > _avg else 0 for v in _px]

            _kept, _hashes = [], []
            _min_keep = min(2, len(custom_pre))
            for _p in custom_pre:
                try:
                    _h = _pre_hash(_p)
                except Exception:
                    continue
                if any(sum(1 for _a, _b in zip(_h, _x) if _a != _b) < 4 for _x in _hashes):
                    continue
                _kept.append(_p)
                _hashes.append(_h)
            if len(_kept) >= _min_keep:
                custom_pre = _kept
                job["pre_images"] = _kept
        except Exception as _err:  # noqa: BLE001
            log("WARN", f"A1 실사 컷 중복 제거 건너뜀: {str(_err)[:120]}")
    if conf["key"] in COMMA_FORMAT_CHANNELS and custom_pre:
        custom_pre = _comma_scene_images(custom_pre)   # 4구간 ↔ 사진 2~4장 순환(4장 1:1)
    mandatory_line = str(job.get("mandatory_line") or "").strip()
    if str(job.get("extra_hint") or "").strip():
        extra_hint = (extra_hint + " / " if extra_hint else "") + str(job.get("extra_hint")).strip()
    if mandatory_line:
        extra_hint = ((extra_hint + " / ") if extra_hint else "") + \
            f'화면 자막과 낭독에 다음 문장을 글자 그대로 반드시 포함: "{mandatory_line}"'
    retry_ctx = _job_retry_context(db, job)
    force_alt = bool(retry_ctx.get("force_alt"))
    if force_alt:
        extra_hint = ((extra_hint + " / ") if extra_hint else "") + \
            "이전 시도 실패 — 같은 주제·대본은 유지하고 장면 image_query 는 다른 검색어로 보강하라(주제·소재 교체 금지)"

    # 2026-12-23: 신규 제작만 — 채널의 최신 활성 지침(script)을 extra_hint에 합쳐 대본 프롬프트에 주입
    if int(revision_round or 0) == 0:
        try:
            from mw_channel_guidance import active as _guidance_active, hint as _guidance_hint
            _ga = _guidance_active(db, conf["key"])
            _g = _guidance_hint(db, conf["key"], ("script",))
        except Exception:  # noqa: BLE001
            _ga, _g = None, ""
        job["guidance_version"] = int((_ga or {}).get("version") or 0)
        # 2026-12-29 GL-2: 버전만 찍히고 지침 문자열이 비던 혼동 방지 — 대본 프롬프트(compose_script)에
        #   실제로 들어간 경우만 True. 뉴스·오늘의 한 장은 뮤즈 대본 경로라 여기 대본 프롬프트를 안 쓰므로 False.
        job["guidance_injected"] = bool(_g) and not job.get("news_issue") and conf["key"] != "gakkeum"
        if _g:
            extra_hint = ((extra_hint + " / ") if extra_hint else "") + _g
    _gkb = _gakkeum_cardnews_blocked(job, conf)
    if _gkb is not None:
        return {**_gkb, "channel": conf["key"], "topic": topic}
    if fr_snap:      # 2027-01-02 FLOW — 재개: 저장 snapshot 대본 그대로(LLM 재호출 0)
        script = json.loads(json.dumps(fr_snap.get("script") or {}, ensure_ascii=False))
        script_src = "flow_resume"
    elif job.get("news_issue"):
        # 2026-12-24 N7 — 뉴스는 뮤즈 대본만(script_src="muse"). compose_script(서버 대체 대본) 호출 금지.
        script, script_src = _news_muse_script(job, job.get("muse_prepared") or {}), "muse"
        if not script.get("scenes") or not _validate_script(script, conf=conf, news=True):
            return {**_news_compose_blocked(job, "muse"), "channel": conf["key"], "topic": topic}
    elif conf["key"] == "gakkeum":
        # 2026-12-24 CN — 오늘의 한 장: 소재·대본은 뮤즈 전담(job["cardnews_prepared"]). 서버 LLM 대본 생성 금지.
        script = _cardnews_muse_script(job, job.get("cardnews_prepared") or {})
        script_src = "muse-cardnews"
        # 2026-12-24 CN(v1.2) — 마지막 장면 text 는 cta_sns.line('구독') 이고 질문·구독은 마지막 tts 줄에 있다
        # → _validate_script(news=True) 로 낭독 tts 의 구독 안내를 인정한다(뉴스 경로와 같은 플래그 · found TASK-146 필수 보완 1)
        if not _cardnews_validate(script.get("cardnews")) or not _validate_script(script, conf=conf, news=True):
            return {**_cardnews_compose_blocked(job, "muse_cardnews"), "channel": conf["key"], "topic": topic}
    else:
        script, script_src = compose_script(job, conf, extra_hint=extra_hint)
        script = _apply_mandatory_line(script, mandatory_line)
    # 2026-12-22: 캐비넷 상품은 대본 뒤 1회 라이트 판정(대본·3초 훅·사진 배치) — 차단은 '편집 문제'(재제작 1회)
    if str(job.get("cabinet_page_id") or "").strip() and not bypass_meeting and int(revision_round or 0) == 0:
        from mw_a1_meeting import shop_script_fit_check
        fit = shop_script_fit_check(job, conf, script, custom_pre, str(job.get("hook") or ""), db=db)
        if fit.get("result") != "pass":
            _unavail = fit.get("model") == "unavailable"
            _retry = False if _unavail else _cabinet_edit_retry_or_reject(
                job, "제작회의(대본·훅·사진) 차단 — " + "; ".join(fit.get("reasons") or []))
            return {"ok": False, "reason": "meeting_blocked", "meeting": fit, "job": job,
                    "channel": conf["key"], "topic": topic,
                    "failure_class": "transient" if _unavail else "deterministic",
                    "fail_cause": "meeting_unavailable" if _unavail else ("edit_issue" if _retry else "meeting_blocked"),
                    "cabinet_edit_retry": bool(_retry)}
        job["meeting"] = fit
        job["meeting_guidance_injected"] = bool(fit.get("guidance_injected"))   # 2026-12-29 GL-2(v1.1): 회의 지침 실제 주입 기록
    if conf["key"] == "nyunkkambbak" and job.get("chart_type"):
        script["chart_type"] = job["chart_type"]
    if job.get("news_infographic") and not job.get("news_issue"):
        script["news_source"] = {"name": str(job.get("news_source_name") or ""), "date": str(job.get("news_source_date") or ""),
                                  "url": str(job.get("article_url") or "")}
    if (conf["key"] == "lighthouse" and not job.get("news_issue") and not job.get("news_infographic")
            and (((meeting or {}).get("checks") or {}).get("visual") or {}).get("card_required")):
        script["card_required"] = True
        _csn = str(job.get("news_source_name") or "").strip()
        if _csn:
            script["news_source"] = {"name": _csn, "date": str(job.get("news_source_date") or job.get("run_date") or ""),
                                      "url": str(job.get("article_url") or "")}
    # 2026-12-20 품질 규칙 — 등대지기 구체 수치 명시(하드): 숫자+단위가 없으면 힌트 1회 재생성 → 그래도 없으면 차단
    if conf["key"] in QUALITY_CONCRETE_NUMBER_CHANNELS and not _has_concrete_number(script):
        if job.get("news_issue"):
            return {**_news_compose_blocked(job, "no_concrete_number"), "channel": conf["key"], "topic": topic}
        _prev_script = script
        script, script_src = compose_script(job, conf, extra_hint=((extra_hint + " / ") if extra_hint else "") +
                                            "금액·기간·대상 등 구체적인 숫자를 대본에 반드시 넣어라(예: 기초연금 40만원, 신청 12월 24일까지). '어느 정도' 같은 두루뭉술한 표현 금지.")
        script = _carry_script_meta(_prev_script, _apply_mandatory_line(script, mandatory_line))
        if not _has_concrete_number(script):
            verdict = {"overall": "fail", "summary": "구체 수치 없음(시니어 대본 규칙) — deterministic 차단",
                       "items": {}, "fatal_defects": ["no_concrete_number"], "model": "precheck:no_concrete_number",
                       "duration_probe": 0}
            log("WARN", f"A1 구체 수치 차단 {conf['name']} · {topic[:40]}")
            return {"ok": False, "reason": "no_concrete_number", "verdict": verdict, "failure_class": "deterministic",
                    "fail_cause": "no_concrete_number", "mp4": "", "video_url": "", "thumb_url": "", "duration": 0,
                    "job": job, "title": topic[:120], "script": script}
    if conf["key"] == "vector":
        _vt_chars = sum(len(re.sub(r"\s", "", str(s.get("tts") or s.get("text") or ""))) for s in (script.get("scenes") or []))
        if _vt_chars < 108 or _vt_chars > 124:
            if job.get("news_issue"):
                return {**_news_compose_blocked(job, "vector_chars"), "channel": conf["key"], "topic": topic}
            _prev_script = script
            script, script_src = compose_script(job, conf, extra_hint=((extra_hint + " / ") if extra_hint else "") +
                                                f"전체 tts 글자 수(공백 제외)가 {_vt_chars}자다. 20~25초(절대 35초 초과 금지)에 맞게 공백 제외 108~124자로 다시 맞춰라.")
            script = _carry_script_meta(_prev_script, _apply_mandatory_line(script, mandatory_line))
            job["script_meta"] = {"source": script_src, "scenes": len(script.get("scenes") or [])}
    if custom_pre and not fr_snap and len(script.get("scenes") or []) != len(custom_pre):
        # 사진 4장 ↔ 장면 수를 맞춘다(가이드로도 4장면을 요청하지만 어긋나면 한 번 더).
        h = (f"장면을 정확히 {len(custom_pre)}개로 구성하라. 사진 순서: "
             + ", ".join(Path(p).stem for p in custom_pre))
        _prev_script = script
        script, script_src = compose_script(job, conf, extra_hint=((extra_hint + " / ") if extra_hint else "") + h)
        script = _carry_script_meta(_prev_script, _apply_mandatory_line(script, mandatory_line))
    if str(job.get("publish_track") or "") == "shop23":
        slug_m = re.search(r"slug:\s*([A-Za-z0-9_\-]+)", str(job.get("memo") or ""))
        if slug_m:
            prow = _one(db, "select json_agg(x) as rows from (select images from public.commerce_products where slug = " + lit(slug_m.group(1)) + " limit 1) x")
            rel_imgs = prow.get("images") if isinstance(prow.get("images"), list) else []
            root_dir = Path(__file__).resolve().parent.parent
            script["product_images"] = [str(root_dir / str(r).lstrip("/")) for r in rel_imgs if str(r).strip()]
    job["script_meta"] = {"source": script_src, "scenes": len(script.get("scenes") or [])}

    # 장면 정합성 사전 검증 (custom_pre 가 있으면 자동 소싱 대신 그 사진을 그대로 쓰고, 비전 검증은 건너뛴다)
    # 2027-01-02 FLOW — 재개(fr_snap)는 저장 snapshot 의 검증 완료 pre_images 를 그대로 쓴다(재소싱·재검증 0)
    try:
        from mw_a1_images import ensure_scene_images, verify_scene_images
        if fr_snap is not None:
            pre_images = json.loads(json.dumps(fr_snap.get("pre_images") or [], ensure_ascii=False))
            _saved_pre = [str(x) for x in (fr_snap.get("custom_pre") or []) if str(x or "").strip()]
            if _saved_pre:
                custom_pre = _saved_pre
            bad = []
        else:
            pre_images = ensure_scene_images(script, conf, video_id, str(script.get("title") or ""), log_fn=log,
                                             pre_images=custom_pre or None, alt=force_alt)
            pre_images = verify_scene_images(script, pre_images, conf, video_id, log_fn=log)
            bad = [r for r in (pre_images or []) if str(r.get("match") or "") not in ("verified", "custom_ok")]
        if (bad or not pre_images) and fr_snap is None:
            if str(conf.get("key") or "") == "gakkeum" and isinstance(script.get("cardnews"), dict):
                # 2026-12-24 CN(v1.2) — 카드뉴스 카드 렌더 실패는 대체 이미지 소싱·재시도 없이 deterministic 차단
                return {**_cardnews_render_blocked(job, bad or pre_images or []), "channel": conf["key"], "topic": topic}
            err_bad = [r for r in (pre_images or []) if str(r.get("match") or "") == "error"]
            cause = "image_verify_error" if err_bad else "mismatch_images"
            verdict = {"overall": "fail",
                       "summary": ("장면 이미지 Vision 검증 중 오류가 발생했습니다(image_verify_error)" if err_bad
                                   else "장면 이미지가 대본과 맞지 않아 렌더하지 않습니다(mismatch_images)"),
                       "items": {}, "fatal_defects": [cause], "model": "precheck:" + cause, "duration_probe": 0}
            log("WARN", f"A1 장면 정합성 차단 {video_id[:8]} · {conf['name']} · {topic[:40]} — " + ", ".join(f"#{r.get('scene')} {r.get('match')}" for r in bad)[:160])
            return {"ok": False, "video_id": video_id, "reason": cause, "verdict": verdict,
                    "failure_class": "transient", "fail_cause": cause,
                    "mp4": "", "video_url": "", "thumb_url": "", "duration": 0, "job": job,
                    "title": (script.get("title") or topic)[:120], "script": script}
    except Exception as error:
        if getattr(error, "reason", "") == "image_stage_timeout":   # 2027-01-02 P4 — 이미지 단계 상한 초과 → 일시 보류
            cause = "image_stage_timeout"
            verdict = {"overall": "fail", "summary": "이미지 단계 시간 상한을 넘어 렌더를 보류했습니다(image_stage_timeout)",
                       "items": {}, "fatal_defects": [cause], "model": "precheck:" + cause, "duration_probe": 0}
            log("WARN", f"A1 이미지 단계 상한 초과 — 중단·보류 {video_id[:8]}: {str(error)[:120]}")
            return {"ok": False, "video_id": video_id, "reason": cause, "verdict": verdict,
                    "failure_class": "transient", "fail_cause": cause,
                    "mp4": "", "video_url": "", "thumb_url": "", "duration": 0, "job": job,
                    "title": (script.get("title") or topic)[:120], "script": script}
        verdict = {"overall": "fail", "summary": "장면 이미지 검증 중 오류가 발생했습니다",
                  "items": {}, "fatal_defects": ["image_verify_error"], "model": "precheck:error", "duration_probe": 0}
        log("WARN", f"A1 장면 검증 오류 {video_id[:8]}: {type(error).__name__}: {str(error)[:120]}")
        return {"ok": False, "video_id": video_id, "reason": "image_verify_error", "verdict": verdict,
                "failure_class": "transient", "fail_cause": "image_verify_error",
                "mp4": "", "video_url": "", "thumb_url": "", "duration": 0, "job": job,
                "title": (script.get("title") or topic)[:120], "script": script}

    try:
        from mw_a1_images import check_scene_duplicates
        dups = [] if (custom_pre or fr_snap is not None) else check_scene_duplicates(pre_images, reuse_zoom_ok=bool((conf.get("image_policy") or {}).get("reuse_zoom_ok")))
        if dups:
            cause = "duplicate_scene_images"
            verdict = {"overall": "fail",
                       "summary": "장면 이미지가 서로 같거나 거의 같아 렌더하지 않습니다(duplicate_scene_images)",
                       "items": {}, "fatal_defects": [cause], "model": "precheck:" + cause, "duration_probe": 0}
            log("WARN", f"A1 장면 중복 차단 {video_id[:8]} · {conf['name']} — "
                        + ", ".join(f"#{d['scene']}≈#{d['same_as']}" for d in dups)[:160])
            return {"ok": False, "video_id": video_id, "reason": cause, "verdict": verdict,
                    "failure_class": "transient", "fail_cause": cause,
                    "mp4": "", "video_url": "", "thumb_url": "", "duration": 0, "job": job,
                    "title": (script.get("title") or topic)[:120], "script": script}
    except Exception as error:  # noqa: BLE001
        log("WARN", f"A1 장면 중복 검사 오류 {video_id[:8]}: {str(error)[:120]}")

    # 2026-12-25 SHP — MP4 렌더 전 상품 사진 옵션·색상·용량 일관성 사전 검수(쇼핑 2채널 · 상품 사진 2장 이상).
    # 사진이 서로 다른 옵션(색상·용량·사이즈·모델·브랜드)이면 렌더·TTS 비용을 쓰기 전에 차단한다.
    try:
        from mw_a1_images import check_option_consistency
        opt_chk = {} if fr_snap is not None else check_option_consistency(script, pre_images, conf, video_id, log_fn=log)
        if opt_chk.get("checked") and not opt_chk.get("ok"):
            cause = "option_mix_images"
            verdict = {"overall": "fail",
                       "summary": "상품 사진 옵션이 섞여 있어 렌더하지 않습니다(option_mix_images) — " + str(opt_chk.get("reason") or "")[:200],
                       "items": {}, "fatal_defects": [cause], "model": "precheck:" + cause, "duration_probe": 0}
            log("WARN", f"A1 옵션 혼입 차단 {video_id[:8]} · {conf['name']} — {str(opt_chk.get('reason') or '')[:140]}")
            return {"ok": False, "video_id": video_id, "reason": cause, "verdict": verdict,
                    "failure_class": "deterministic", "fail_cause": cause,
                    "mp4": "", "video_url": "", "thumb_url": "", "duration": 0, "job": job,
                    "title": (script.get("title") or topic)[:120], "script": script}
    except Exception as error:  # noqa: BLE001
        log("WARN", f"A1 옵션 일관성 검사 오류 {video_id[:8]}: {str(error)[:120]}")

    # 2027-01-02 FLOW — 쇼핑 2채널 0·1번 컷 AI 클립 계획(FLOW_CLIP_ENABLED=0 이면 호출 0) · 재개면 저장된 pass 클립만
    _flow_clips: dict = {}
    if fr_snap is not None:
        for _c in (fr.get("clips") or []):
            if isinstance(_c, dict) and str(_c.get("gen_type") or "") == "ai" and str(_c.get("path") or ""):
                _flow_clips[int(_c.get("scene_idx") if _c.get("scene_idx") is not None else 0)] = str(_c["path"])
    elif conf["key"] in COMMA_FORMAT_CHANNELS:
        _fp = _flow_plan_shopping(db, job, conf, script, pre_images, custom_pre, video_id)
        if _fp.get("await"):
            return _fp["result"]
        _flow_clips = _fp.get("clips") or {}
    if _flow_clips:
        _sc_list = script.get("scenes") or []
        for _i, _cp in _flow_clips.items():
            if 0 <= int(_i) < len(_sc_list) and Path(str(_cp)).is_file():
                _sc_list[int(_i)]["clip"] = str(_cp)
        log("INFO", f"A1 FLOW 클립 씬 {len(_flow_clips)}컷 {video_id[:8]} → {sorted(_flow_clips.keys())}")

    mp4, draft_json, render_out, bgm_used, images = render_video(script, conf, video_id, conf.get("label") or channel_name,
                                                                  pre_images=custom_pre or None, job=job)
    job["bgm_used"] = bgm_used
    job["images_meta"] = images
    duration = ffprobe_duration(mp4)
    _fit1 = _fit_of(render_out)          # 2027-01-02 VIDOPT P1 — 자동 길이맞춤 지표(기본 OFF 면 rounds 0)
    _fit_tag = f" · fit {_fit1['rounds']}회 {_fit1['rate_final']}" if _fit1["rounds"] > 0 else ""
    log("INFO", f"A1 렌더 완료 {video_id[:8]} · {duration:.2f}초 · {mp4.stat().st_size} bytes{_fit_tag}")
    _fit_final_sec = duration            # 자동 길이맞춤 뒤(첫 렌더) 길이 — 아래 재렌더 백스톱과 구분해 지표로 남긴다
    
    # TTS 캘리브레이션 기록 (정상 길이 범위일 때만)
    if conf["min_s"] <= duration <= conf["max_s"]:
        tts_chars = sum(len(re.sub(r"\s", "", str(s.get("tts") or s.get("text") or ""))) 
                        for s in (script.get("scenes") or []))
        try:
            record_tts_calib(conf, tts_chars, duration)
        except Exception as error:
            log("WARN", f"TTS 캘리브레이션 기록 오류 {video_id[:8]}: {str(error)[:120]}")

    # 길이 보정 1회: 범위를 벗어나면 대본 분량을 다시 조정해 한 번 더 렌더한다.
    retries = 0
    rate_pct = _rate_pct(conf["rate"])
    while (duration < conf["min_s"] or duration > conf["max_s"]) and retries < 2:
        retries += 1
        target = (float(conf["min_s"]) + float(conf["max_s"])) / 2
        if duration > conf["max_s"]:
            # 길면: 대본을 다시 써 달라고 하기보다 말 빠르기(rate)를 결정적으로 올려 길이를 맞춘다.
            tgt = float(conf["max_s"]) - 1.0          # 상한 바로 아래를 목표로(보정 오차 여유)
            new_pct = int(round((1 + rate_pct / 100.0) * (duration / tgt) * 100 - 100))
            new_pct = max(-20, min(70, new_pct))
            if new_pct > rate_pct:
                rate_pct = new_pct
                mp4, draft_json, render_out, bgm_used, images = render_video(
                     script, conf, video_id, conf.get("label") or channel_name, rate_override=f"{rate_pct:+d}%",
                     pre_images=custom_pre or None, job=job)
                job["bgm_used"] = bgm_used
                job["images_meta"] = images
                duration = ffprobe_duration(mp4)
                log("INFO", f"A1 렌더 재시도 {video_id[:8]} · 속도 {rate_pct:+d}% · {duration:.2f}초")
                continue
        if job.get("news_issue") or conf["key"] == "gakkeum":
            break   # 뉴스·오늘의 한 장은 뮤즈 대본 재작성(compose_script) 금지 — 말 속도 보정 1회 뒤에도 범위 밖이면 그대로 마크 검수로 넘긴다
        chars = int(round(target * _char_rate(conf)))
        prev_chars = sum(len(re.sub(r"\s", "", str(s.get("tts") or s.get("text") or ""))) for s in (script.get("scenes") or []))
        verb = "늘려라" if duration < conf["min_s"] else "줄여라"
        hint = (f"이전 대본은 실제 렌더 {duration:.1f}초(전체 tts {prev_chars}자)였다. 허용 범위는 {conf['min_s']}~{conf['max_s']}초다. "
                f"전체 낭독 시간이 정확히 {target:.1f}초가 되도록 tts 글자 수(공백 제외)를 약 {chars}자로 {verb}. "
                f"장면 수는 그대로 두고 문장만 조정하라.")
        _prev_script = script
        script, script_src = compose_script(job, conf, extra_hint=hint)
        script = _carry_script_meta(_prev_script, _apply_mandatory_line(script, mandatory_line))
        if conf["key"] == "nyunkkambbak" and job.get("chart_type"):
            script["chart_type"] = job["chart_type"]
        job["script_meta"] = {"source": script_src, "scenes": len(script.get("scenes") or [])}
        mp4, draft_json, render_out, bgm_used, images = render_video(script, conf, video_id, conf.get("label") or channel_name,
                                                                      pre_images=custom_pre or None, job=job)
        job["bgm_used"] = bgm_used
        job["images_meta"] = images
        duration = ffprobe_duration(mp4)
        log("INFO", f"A1 렌더 재시도 {video_id[:8]} · {duration:.2f}초")

    # 2027-01-02 VIDOPT P1 — 자동 길이맞춤 지표(로그·evidence.auto_fit) · script_chars = 쇼핑 재렌더율 신호
    _fit_rec = _auto_fit_record(_fit1, _fit_final_sec, str(conf.get("rate") or ""), script)
    if _fit_rec["rounds"] > 0:
        log("INFO", f"A1 자동 길이맞춤 {video_id[:8]} · {_fit_rec['rounds']}회 · {_fit_rec['initial_sec']:.2f}초 → {_fit_rec['final_sec']:.2f}초 · rate {_fit_rec['final_rate']} · 글자 {_fit_rec['script_chars']}")

    # 2026-12-20 품질 규칙 — 1컷이라도 비면 폐기(QM 대기열 진입 직전): 장면 수·파일·대본 컷 확인
    def _empty_cut_reason() -> str:
        sc_list = script.get("scenes") or []
        if not sc_list or len(images or []) != len(sc_list):
            return f"장면 수 불일치(대본 {len(sc_list)}컷 / 이미지 {len(images or [])}장)"
        for idx, row in enumerate(images or []):
            p = str((row or {}).get("path") or "")
            if not p or not Path(p).is_file() or Path(p).stat().st_size < 4000:
                return f"{idx + 1}컷 이미지 비어 있음"
            sc = sc_list[idx] or {}
            if not str(sc.get("text") or "").strip() or not str(sc.get("tts") or sc.get("text") or "").strip():
                return f"{idx + 1}컷 대본 비어 있음"
        return ""

    empty_cut = _empty_cut_reason()
    if empty_cut:
        verdict = {"overall": "fail", "summary": "빈 컷이 있어 폐기합니다(empty_cut) — " + empty_cut,
                   "items": {}, "fatal_defects": ["empty_cut"], "model": "precheck:empty_cut",
                   "duration_probe": round(duration or 0, 2)}
        log("WARN", f"A1 빈 컷 폐기 {video_id[:8]} · {conf['name']} · {topic[:40]} — {empty_cut}")
        _retry = _cabinet_edit_retry_or_reject(job, "empty_cut — " + empty_cut)
        return {"ok": False, "video_id": video_id, "reason": "empty_cut", "verdict": verdict,
                "failure_class": "deterministic", "fail_cause": "edit_issue" if _retry else "empty_cut",
                "cabinet_edit_retry": bool(_retry), "auto_fit": _fit_rec,
                "mp4": str(mp4), "video_url": "", "thumb_url": "", "duration": duration,
                "job": job, "title": (script.get("title") or topic)[:120], "script": script}

    # ---- meta.images 0장 사전 차단 (2026-12-19 #7e8f050f) — 업로드·마크 검수 전에 거른다 ----
    if not _valid_images(images):
        verdict = {"overall": "fail",
                   "summary": "장면 실사/시각 이미지 0장(meta.images 0장) — 배경 그라데이션만 있는 영상은 사전 차단",
                   "items": {}, "fatal_defects": ["no_images"], "model": "precheck:no_images",
                   "duration_probe": round(duration or 0, 2)}
        log("WARN", f"A1 이미지 0장 사전 차단 {video_id[:8]} · {conf['name']} · {topic[:40]}")
        return {"ok": False, "video_id": video_id, "reason": "no_images", "verdict": verdict,
                "failure_class": "transient", "fail_cause": "no_images", "auto_fit": _fit_rec,
                "mp4": str(mp4), "video_url": "", "thumb_url": "", "duration": duration,
                "job": job, "title": (script.get("title") or topic)[:120], "script": script}

    sha = _sha256(mp4)
    storage_key = f"{video_id[:8]}-{conf['key']}-{datetime.now(KST).strftime('%Y%m%d-%H%M%S')}.mp4"
    from concurrent.futures import ThreadPoolExecutor
    
    def _do_thumb() -> str:
        try:
            thumb = make_thumbnail(mp4, str(conf.get("key") or ""))   # 2026-12-27 UD v8 — 등대·벡터만 4~5초(1장면 완성) 캡처
            return upload_to_storage(thumb, storage_key[:-4] + "-thumb.jpg", "image/jpeg")
        except Exception as error:  # noqa: BLE001 - 썸네일 실패는 제작을 막지 않는다
            log("WARN", f"A1 썸네일 업로드 실패 {video_id[:8]}: {type(error).__name__}: {str(error)[:140]}")
            return ""
    
    with ThreadPoolExecutor(max_workers=2) as _pool:
        _fut_thumb = _pool.submit(_do_thumb)
        video_url = upload_to_storage(mp4, storage_key)
        thumb_url = _fut_thumb.result()

    verdict = audit_video(mp4, job, conf, script, duration)
    if job.get("news_issue") and not (float(conf["min_s"]) <= float(duration or 0) <= float(conf["max_s"])):
        # 2026-12-24 N3(G6) — 뉴스 2채널 길이 판정은 ffprobe 실측이 우선: 범위 밖이면 마크 판정과 무관하게 반려
        verdict["overall"] = "fail"
        _dfatal = _fatal_list(verdict)
        _dtag = f"item2_duration_code:{float(duration or 0):.2f}s"
        if _dtag not in _dfatal:
            _dfatal.append(_dtag)
        verdict["fatal_defects"] = _dfatal
    log("INFO", f"마크 검수 {video_id[:8]} → {verdict.get('overall')} ({verdict.get('model')})")

    title = (script.get("title") or topic)[:120]
    if verdict.get("overall") != "pass":
        _retry = _cabinet_edit_retry_or_reject(job, "mark_fail — 마크 검수 " + str(verdict.get("overall") or "fail"))
        return {"ok": False, "video_id": video_id, "reason": "mark_fail", "verdict": verdict,
                "failure_class": "deterministic", "fail_cause": "edit_issue" if _retry else "mark_fail",
                "cabinet_edit_retry": bool(_retry), "auto_fit": _fit_rec,
                "mp4": str(mp4), "video_url": video_url, "thumb_url": thumb_url, "duration": duration,
                "job": job, "title": title, "script": script}

    review_id = insert_review(
        db, video_id=video_id, job=job, conf=conf, title=title, mp4=mp4, video_url=video_url,
        verdict=verdict, duration=duration, sha=sha, revision_round=revision_round,
        parent_id=parent_id, revision_note=revision_note, thumb_url=thumb_url,
        script=script,
    )
    return {"ok": True, "review_id": review_id, "video_id": video_id, "video_url": video_url,
            "thumb_url": thumb_url, "duration": duration, "verdict": verdict, "title": title,
            "sha": sha, "file_path": str(mp4), "job": job, "auto_fit": _fit_rec}


# ====================================================================== 구글 플로우 클립 연결 (2027-01-02 FLOW)
FLOW_CLIP_SCENES = (0, 1)      # 쇼핑 2채널 AI 후보 — 0번(훅)·1번(특징)만 · 2·3번은 기존 실물 컷 그대로


def _flow_plan_shopping(db, job: dict, conf: dict, script: dict, pre_images: list, custom_pre: list,
                        video_id: str) -> dict:
    """쇼핑 2채널 0·1번 컷 AI 클립 계획 → flow.queue 등록. FLOW_CLIP_ENABLED=0 이면 {}(호출 0).

    반환: {"clips": {scene_idx: mp4}} (이미 pass 기록 있는 drop) | {"await": True, "result": {...}} | {"clips": {}}
    """
    try:
        import mw_flow_clip as FC
        if not FC.enabled():
            return {"clips": {}}
        scenes = script.get("scenes") or []
        if not scenes or not pre_images:
            return {"clips": {}}
        import mw_quality_gate as QG
        plan_src = []
        for idx in FLOW_CLIP_SCENES:
            if idx >= len(scenes) or idx >= len(pre_images):
                continue
            row = pre_images[idx] if isinstance(pre_images[idx], dict) else {}
            # 업로드 소재는 가공 전 원본 상품 사진(custom_pre) 우선 — 장면용 크롭·패드본(pre_images.path)은 폴백
            path = str(custom_pre[idx]).strip() if idx < len(custom_pre) and str(custom_pre[idx] or "").strip() else ""
            if not path or not Path(path).is_file():
                path = str(row.get("path") or "").strip()
            if not path or not Path(path).is_file():
                continue
            try:
                pre = QG.pre_img_gate(path, channel=str(conf.get("key") or ""))
            except Exception as error:  # noqa: BLE001 — PRE 오류 → 그 컷은 실물 유지(0원)
                log("WARN", f"A1 FLOW PRE 오류 {video_id[:8]} #{idx + 1}: {type(error).__name__}: {str(error)[:120]}")
                continue
            if str(pre.get("decision") or "") != "ai_video" or pre.get("skipped") is True:
                continue
            plan_src.append((idx, path))
        if not plan_src:
            return {"clips": {}}
        now = datetime.now(KST)
        deadlines = FC.shopping_deadlines(str(conf.get("key") or ""), now=now, job=job)
        snapshot = {"job": job, "script": script, "pre_images": pre_images, "custom_pre": custom_pre,
                    "video_id": video_id,
                    "checked": {"price": job.get("price"), "valid_until": job.get("valid_until"),
                                "in_stock": bool(job.get("in_stock", True))}}
        prepared = FC.prepare(db, kind="shopping", channel=str(conf.get("key") or ""),
                              target={"video_id": video_id, "scene_idxs": [i for i, _ in plan_src],
                                      "title": str(script.get("title") or ""),
                                      "slot_key": str(job.get("slot_key") or ""),
                                      "publish_at": deadlines.get("publish_at") or ""},
                              sources=[{"clip": n, "scene_idx": idx, "orig": path}
                                       for n, (idx, path) in enumerate(plan_src, 1)],
                              prompts=FC.flow_prompts("shopping", [i for i, _ in plan_src]),
                              snapshot=snapshot, deadline_generate=deadlines["deadline_generate"],
                              deadline_final=deadlines["deadline_final"], now=now)
        if not prepared.get("ok"):
            log("WARN", f"A1 FLOW 준비 실패 {video_id[:8]}: {prepared.get('reason')}")
            return {"clips": {}}
        jobrec = prepared.get("job") or {}
        ready = FC.pass_clips(jobrec)
        if ready:
            return {"clips": ready}
        log("INFO", f"A1 FLOW 대기(await_clip) {video_id[:8]} · job {prepared.get('job_id')} · {len(plan_src)}클립")
        return {"await": True, "result": {
            "ok": False, "video_id": video_id, "reason": "flow_await_clip", "failure_class": "pending",
            "fail_cause": "flow_await_clip", "flow_job_id": str(prepared.get("job_id") or ""),
            "mp4": "", "video_url": "", "thumb_url": "", "duration": 0, "job": job,
            "title": str(script.get("title") or "")[:120], "script": script}}
    except Exception as error:  # noqa: BLE001 — FLOW 오류는 렌더를 막지 않는다(0원 경로 그대로)
        log("WARN", f"A1 FLOW 계획 오류 {video_id[:8]}: {type(error).__name__}: {str(error)[:140]}")
        return {"clips": {}}


def flow_recheck_snapshot(db, snapshot: dict, *, today: str | None = None, fetch=None) -> dict:
    """재개 시 가격·품절·유효기간 재확인(뮤즈 P2) — 통과만 ok. 변동·확인 불가 = fail(0원 폴백)."""
    checked = snapshot.get("checked") if isinstance(snapshot, dict) else {}
    checked = checked if isinstance(checked, dict) else {}
    job = snapshot.get("job") if isinstance(snapshot, dict) else {}
    job = job if isinstance(job, dict) else {}
    day = str(today or datetime.now(KST).date().isoformat())[:10]
    vu = str(checked.get("valid_until") or job.get("valid_until") or "")[:10]
    if vu and vu < day:
        return {"ok": False, "reason": "valid_until_expired", "valid_until": vu, "checked_on": day}
    if checked.get("in_stock") is False:
        return {"ok": False, "reason": "out_of_stock_snapshot", "checked_on": day}
    if callable(fetch):
        try:
            res = fetch(job) or {}
        except Exception as error:  # noqa: BLE001
            return {"ok": False, "reason": "recheck_error: " + type(error).__name__, "checked_on": day}
        verdict = str(res.get("verdict") or "")
        if verdict == "ok" or res.get("ok") is True:
            return {"ok": True, "reason": "recheck_ok", "verdict": verdict, "checked_on": day}
        return {"ok": False, "reason": "recheck_" + (verdict or "failed"), "verdict": verdict,
                "detail": str(res.get("reason") or "")[:160], "checked_on": day}
    try:
        from mw_cabinet import recheck_price_stock
        if not str(job.get("link") or "").strip():
            return {"ok": True, "reason": "recheck_no_link_skip", "checked_on": day}
        res = recheck_price_stock(job) or {}
        verdict = str(res.get("verdict") or "")
        if res.get("ok") is True or verdict == "ok":
            return {"ok": True, "reason": "recheck_ok", "verdict": verdict, "checked_on": day}
        return {"ok": False, "reason": "recheck_" + (verdict or "failed"), "verdict": verdict,
                "detail": str(res.get("reason") or "")[:160], "checked_on": day}
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": "recheck_error: " + type(error).__name__, "checked_on": day}


def resume_flow_job(db, flow_job: dict, clips: list | None = None) -> dict:
    """flow.queue 잡 1건 → 저장 snapshot 으로 produce_video 재진입(mw_flow_clip.poll 이 호출).

    2027-01-02 FLOW — LLM 재호출 0(저장 대본) · 같은 video_id · 같은 insert_review 경로 · 멱등(poll 은 assembling 재처리 금지).
    가격·품절·유효기간 재확인(뮤즈 P2): 변동·확인 불가 → 클립을 쓰지 않고 0원 폴백으로 렌더한다.
    """
    snap = flow_job.get("snapshot") if isinstance(flow_job.get("snapshot"), dict) else {}
    if not snap or str(flow_job.get("kind") or "") != "shopping":
        return {"ok": False, "status": "fallback_zero", "reason": "snapshot_missing"}
    job = dict(snap.get("job") or {})
    job_id = str(flow_job.get("job_id") or "")
    use_clips = list(clips if clips is not None else (flow_job.get("clip_results") or []))
    recheck = flow_recheck_snapshot(db, snap)
    if not recheck.get("ok"):
        log("WARN", f"A1 FLOW 재개 재확인 불가({recheck.get('reason')}) {job_id} → 0원 폴백(클립 미사용)")
        use_clips = []
    rec = {"job_id": job_id, "video_id": str(snap.get("video_id") or ""), "snapshot": snap,
           "clips": [c for c in use_clips if isinstance(c, dict)], "recheck": recheck}
    try:
        res = produce_video(db, job, flow_resume=rec) or {}
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "status": "fallback_zero",
                "reason": f"resume_error: {type(error).__name__}: {str(error)[:160]}"}
    ok = bool(res.get("ok"))
    return {"ok": ok, "status": "done" if ok else "fallback_zero",
            "reason": str(res.get("reason") or res.get("fail_cause") or ""),
            "review_id": str(res.get("review_id") or ""), "video_id": str(res.get("video_id") or job_id),
            "title": str(res.get("title") or ""), "duration": float(res.get("duration") or 0),
            "note": ("재확인 변동 → 0원 폴백" if not recheck.get("ok") else "")}


# ====================================================================== 계획 슬롯(01:00·03:00) 다중 채널 제작 (2026-12-19)
WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _resolve_channel_key(raw: str) -> str:
    raw = str(raw or "").strip()
    if raw in CHANNELS:
        return raw
    return NAME_TO_KEY.get(raw, "")


def plan_slot_channels(slot: dict, slot_key: str, now) -> list:
    """계획 슬롯 → [(channel_key, count), ...].

    · detail.targets 가 있으면 그대로 — night-shop-0100: comma×2 · commafinds×2
    · 없고 원 slot_key(또는 detail.rescheduled_from) 가 night-nonshop-0300 이면
      요일 키(mon..sun)의 한글 채널명 배열(예: sat → ["눈깜빡"])을 채널 키로 바꿔 각 1편
    """
    d = slot.get("detail") or {}
    targets = d.get("targets")
    if isinstance(targets, list) and targets:
        out: list = []
        for t in targets:
            if not isinstance(t, dict):
                continue
            key = _resolve_channel_key(str(t.get("channel") or ""))
            if not key:
                continue
            try:
                count = max(1, int(t.get("count") or 1))
            except (TypeError, ValueError):
                count = 1
            out.append((key, count))
        return out
    base_key = str(d.get("rescheduled_from") or slot_key or "")
    if base_key == "night-nonshop-0300":
        wkey = WEEKDAY_KEYS[(int(now.isoweekday()) - 1) % 7]
        out = []
        for name in (d.get(wkey) or []):
            key = _resolve_channel_key(str(name))
            if key:
                out.append((key, 1))
        return out
    return []


def _plan_queue_task(db, channel_key: str, channel_name: str, exclude: list | None = None) -> dict:
    """계획 슬롯 대기 소재 1건 — public.tasks 의 pending '[영상제작] <채널명|채널키> — 주제' (가장 오래된 것).

    '[긴급 영상제작]' 은 긴급 슬롯 전용이라 쓰지 않는다(중복 제작 방지).
    """
    likes = " or ".join(
        f"title like {lit('[영상제작] ' + name + ' — %')}" for name in (channel_name, channel_key) if name
    )
    if not likes:
        return {}
    not_in = ""
    if exclude:
        not_in = " and id::text not in (" + ", ".join(lit(str(x)) for x in exclude) + ")"
    rows = _rows(db, f"""
    select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from (
      select id::text as id, title, coalesce(description, '') as description, created_at::text as created_at
      from public.tasks
      where status = 'pending' and ({likes}){not_in}
      order by created_at asc limit 1) t
    """)
    return rows[0] if rows else {}



# 2027-01-01 R-1~R-3 — 슬롯 내부 대체 루프(불합격 1건으로 슬롯을 멈추지 않는다 · 같은 슬롯 안에서 다음 상품)
SLOT_MAX_ITEM_TRIES = 4            # 슬롯 내 아이템 시도 상한(무한루프 0)
SUBSTITUTE_BREAKER_STREAK = 2      # 같은 사유 연속 2건 → circuit breaker(system_suspect) 로 루프 중단
SUBSTITUTE_ITEM_CAUSES = ("option_mix_images", "empty_cut", "no_concrete_number", "mark_fail")   # 그 상품 고유 결함
SUBSTITUTE_RESTOCKABLE_CAUSE = {"option_mix_images": "MULTI_OPTION_MIX"}


def _item_delay_sec() -> float:
    """R-6/R-11 아이템 간 최소 간격(초) — 환경변수 SHOP_ITEM_DELAY_SEC(기본 10 · 테스트는 0 으로 패치)."""
    try:
        return max(0.0, float(str(os.environ.get("SHOP_ITEM_DELAY_SEC", "10") or "0").strip()))
    except ValueError:
        return 0.0


def _reject_code_of(reason: str) -> str:
    """탈락 사유 → 표준 코드(MULTI_OPTION_MIX 등) — 실패하면 ''."""
    try:
        from mw_cabinet import _reject_code
        return _reject_code(reason)
    except Exception:  # noqa: BLE001
        return ""


def _substitute_reject_reason(cause: str, result: dict) -> str:
    """R-2 — 상품 결함 확정 → 재입고 가능 코드가 붙는 탈락 사유(문자열)."""
    verdict = (result or {}).get("verdict") or {}
    summary = str(verdict.get("summary") or "").split("—")[0].strip()[:120]
    if cause == "option_mix_images":
        return ("옵션 혼입 — " + (summary or "상품 사진 옵션 혼입(MULTI_OPTION_MIX)"))[:300]
    if cause == "empty_cut":
        return ("이미지 부족·빈 컷 — " + (summary or "렌더 결과 빈 컷"))[:300]
    if cause == "no_concrete_number":
        return ("구체적 수치 없음 — " + (summary or "대본에 구체 수치 없음"))[:300]
    if cause == "mark_fail":
        return ("마크 검수 불합격 — " + (summary or "1차 검수 불합격"))[:300]
    return str(verdict.get("summary") or cause or "상품 결함")[:300]


def _produce_cabinet_substitute(db, conf: dict, slot: dict, slot_key: str, run_date: str,
                                checked_out: set, pre_fields: dict | None = None) -> dict:
    """R-1 대체 루프 — 캐비넷 상품 1건이 '그 상품 고유 결함'으로 불합격이면 같은 슬롯 안에서 다음 상품으로 계속 시도한다.

    · 결정적(deterministic) 상품 결함: 그 상품만 탈락(재입고 가능 코드) 처리 → 즉시 다음 상품(냉각 0 · 아이템 간 SHOP_ITEM_DELAY_SEC).
    · 같은 사유 연속 2건 → circuit breaker(system_suspect) 로 루프 중단(재고 소진 방지).
    · transient → 기존 재시도 규칙(호출부 transient 처리).
    · SLOT_MAX_ITEM_TRIES(4) 소진 → exhausted True(호출부 blocked_substitute).
    반환: {"ok", "result", "job", "tries", "breaker", "exhausted", "transient", "cabinet_empty", "edit_retry"}
    """
    tries: list = []
    last_cause = ""
    streak = 0
    result: dict = {}
    job: dict = {}
    detail = slot.get("detail") or {}
    publish_track = str(detail.get("publish_track") or "")
    delay = _item_delay_sec()
    for n in range(1, SLOT_MAX_ITEM_TRIES + 1):
        if n == 1 and pre_fields:
            cab = {"ok": True, "fields": dict(pre_fields)}
        else:
            cab = cabinet_checkout(conf["key"], today=str(run_date)[:10] or None,
                                   exclude_page_ids=sorted(checked_out)) or {}
        if not cab.get("ok"):
            reason = str(cab.get("reason") or "cabinet_empty")
            if reason == "transient":
                return {"ok": False, "transient": True, "tries": tries, "job": {},
                        "result": {"ok": False, "reason": "cabinet_transient", "failure_class": "transient"}}
            return {"ok": False, "cabinet_empty": reason == "cabinet_empty", "tries": tries,
                    "result": None, "job": {}, "reason": reason}
        fields = cab.get("fields") or {}
        pid = str(fields.get("cabinet_page_id") or "").strip()
        if pid:
            checked_out.add(pid)   # mark_used 성공 여부와 무관하게 즉시 추가 → 같은 실행 안 재출고 금지
        job = {"slot_key": slot_key, "run_date": run_date, "slot_title": slot.get("title") or "",
               "slot_start_min": slot.get("start_min"),
               "channel": conf["key"], "channel_name": conf["name"],
               "publish_track": publish_track, "source": "cabinet", **fields}
        topic = str(job.get("topic") or "")
        log("INFO", f"A1 캐비넷 출고 제작 {slot_key} · {conf['name']} · {topic[:50]}"
                    + (f" (대체 시도 {n}/{SLOT_MAX_ITEM_TRIES})" if n > 1 else ""))
        result = produce_video(db, job) or {}
        if result.get("ok"):
            return {"ok": True, "result": result, "job": job, "tries": tries}
        if result.get("cabinet_edit_retry"):
            return {"ok": False, "edit_retry": True, "result": result, "job": job, "tries": tries}
        if str(result.get("reason") or "") == "flow_await_clip":      # 2027-01-02 FLOW — AI 클립 대기(실패 아님 · 다음 편)
            return {"ok": False, "await_clip": True, "result": result, "job": job, "tries": tries}
        fclass = str(result.get("failure_class") or "deterministic")
        cause = str(result.get("fail_cause") or result.get("reason") or "unknown")
        if fclass == "transient":
            return {"ok": False, "transient": True, "result": result, "job": job, "tries": tries}
        item_defect = (cause in SUBSTITUTE_ITEM_CAUSES
                       or str(result.get("reason") or "") in SUBSTITUTE_ITEM_CAUSES)
        if (not item_defect) or str(result.get("reason") or "") == "meeting_blocked":
            # 시스템·지침·자료 문제(예: meeting_blocked) — 아이템 교체로 풀리지 않으므로 루프 중단(아이템 소진 0)
            return {"ok": False, "system_suspect": True, "result": result, "job": job, "tries": tries}
        reason_text = _substitute_reject_reason(cause, result)
        _reject_cabinet_job(job, reason_text)          # 탈락 + 재입고 가능 코드(예: [MULTI_OPTION_MIX])
        tries.append({"channel": conf["key"], "topic": topic[:120], "cause": cause,
                      "code": _reject_code_of(reason_text), "reject_reason": reason_text[:200],
                      "page_id": pid, "try": n})
        streak = streak + 1 if cause == last_cause else 1
        last_cause = cause
        if streak >= SUBSTITUTE_BREAKER_STREAK:
            return {"ok": False, "breaker": True, "system_suspect": True, "result": result, "job": job,
                    "tries": tries, "cause": cause, "reason": reason_text}
        if n < SLOT_MAX_ITEM_TRIES and delay > 0:
            time.sleep(delay)
    return {"ok": False, "exhausted": True, "result": result, "job": job, "tries": tries,
            "cause": str(result.get("fail_cause") or result.get("reason") or "")}


def _run_planned_production(db, slot: dict, slot_key: str, run_date: str, targets: list) -> dict:
    """계획 슬롯 1개 → 채널별로 [영상제작] 대기 소재를 하나씩 꺼내 A1 제작(제작회의 게이트 포함)한다."""
    from mw_cabinet import cabinet_mode   # 2026-12-22: CABINET_MODE=1 쇼핑 2채널은 캐비넷 출고 경로
    produced: list = []
    skipped: list = []
    blocked: list = []
    transient: list = []      # ② 자동복구: 일시(transient) 실패 — task pending 유지, 러너가 재시도 예약
    tried: dict = {}          # channel_key → 이번 실행에서 이미 시도한 task id
    retry_slots: list = []    # 2026-12-28 WQ-2: 편집 문제 → 같은 상품 재제작 슬롯으로 이관된 슬롯 키
    checked_out: set[str] = set()   # 2026-12-22: 같은 실행 안 캐비넷 재출고 금지
    substitute_exhausted: list = []   # 2027-01-01 R-3: 대체 루프 소진·circuit breaker — '소재 없음+ pause_slot' 대신 blocked_substitute
    pending: list = []                # 2027-01-02 FLOW — AI 클립 대기(flow_await_clip · 실패 아님 · transient 냉각 아님)
    for channel_key, count in targets:
        conf = _channel(channel_key)
        for _ in range(max(1, int(count or 1))):
            if conf["key"] in SHOPPING_CHANNELS and cabinet_mode():
                _d0 = slot.get("detail") or {}
                _pre_ok = (bool(_d0.get("cabinet_precheckout")) and str(_d0.get("assign_source") or "") == "cabinet"
                           and str(_d0.get("cabinet_page_id") or "").strip() != ""
                           and str(_d0.get("channel") or conf["key"]) == conf["key"])
                _pre_fields = ({_k: _d0.get(_k) for _k in _CABINET_PRE_KEYS
                                if _d0.get(_k) not in (None, "", [])} if _pre_ok else None)
                sub = _produce_cabinet_substitute(db, conf, slot, slot_key, run_date, checked_out,
                                                  pre_fields=_pre_fields)
                result = sub.get("result") or {}
                job = sub.get("job") or {}
                topic = str(job.get("topic") or "")
                task_id = ""
                if sub.get("ok") or sub.get("edit_retry"):
                    pass                              # ↓ 공통 성공·재제작 이관 처리
                elif sub.get("transient"):
                    transient.append({"channel": conf["key"], "channel_name": conf["name"], "topic": topic[:120],
                                      "cause": str(result.get("fail_cause") or result.get("reason") or "cabinet_transient"),
                                      "failure_class": "transient", "task_id": ""})
                    continue
                elif sub.get("system_suspect") and not sub.get("breaker") and result.get("reason") == "meeting_blocked":
                    pass                              # ↓ 공통 제작회의 차단 처리(회의 반려)
                elif sub.get("exhausted") or sub.get("breaker"):
                    substitute_exhausted.append({"channel": conf["key"], "channel_name": conf["name"],
                                                 "tried": sub.get("tries") or [], "breaker": bool(sub.get("breaker")),
                                                 "cause": str(sub.get("cause") or result.get("fail_cause") or result.get("reason") or ""),
                                                 "reasons": [str(x)[:200] for x in ((result.get("meeting") or {}).get("reasons") or [])][:3]})
                    continue
                else:                             # 출고 실패(cabinet_empty·transient) 또는 시스템 사유
                    reason = str(sub.get("reason") or result.get("reason") or "cabinet_empty")
                    item = {"channel": conf["key"], "channel_name": conf["name"],
                            "reason": ("캐비넷 대기 상품 없음" if reason == "cabinet_empty" else reason),
                            "cabinet_empty": reason == "cabinet_empty"}
                    if sub.get("system_suspect"):
                        item["system_suspect"] = True
                    if reason == "transient":
                        transient.append({**item, "cause": "cabinet_transient", "failure_class": "transient"})
                    else:
                        skipped.append(item)
                    continue
            else:
                task = _plan_queue_task(db, conf["key"], conf["name"], tried.get(conf["key"]) or [])
                if not task:
                    skipped.append({"channel": conf["key"], "channel_name": conf["name"], "reason": "대기 소재 없음"})
                    break
                raw_title = str(task.get("title") or "")
                topic = raw_title.split(" — ", 1)[1].strip() if " — " in raw_title else raw_title
                task_id = str(task.get("id") or "")
                tried.setdefault(conf["key"], []).append(task_id)
                job = {
                    "slot_key": slot_key, "run_date": run_date, "slot_title": slot.get("title") or "",
                    "slot_start_min": slot.get("start_min"),
                    "channel": conf["key"], "channel_name": conf["name"], "topic": topic,
                    "memo": "", "link": "", "task_id": task_id,
                    "description": task.get("description") or "", "source": "plan",
                    "publish_track": str((slot.get("detail") or {}).get("publish_track") or ""),
                }
                log("INFO", f"A1 계획 제작 {slot_key} · {conf['name']} · {topic[:50]} (task #{task_id[:8]})")
                result = produce_video(db, job)          # 예외는 러너가 retry/failed 로 처리한다
            if result.get("cabinet_edit_retry"):
                _retry_res = _reserve_cabinet_edit_retry(db, job, slot_key) or {}
                if str(_retry_res.get("slot_key") or ""):
                    retry_slots.append(str(_retry_res.get("slot_key")))
                continue
            if sub.get("await_clip") or str(result.get("reason") or "") == "flow_await_clip":
                pending.append({"channel": conf["key"], "channel_name": conf["name"], "topic": topic[:120],
                                "job_id": str(result.get("flow_job_id") or ""),
                                "video_id": str(result.get("video_id") or ""),
                                "cause": "flow_await_clip", "failure_class": "pending"})
                continue
            if result.get("ok"):
                if task_id:
                    db.q(f"update public.tasks set status = 'completed', updated_at = now() "
                         f"where id = {lit(task_id)}::uuid")
                produced.append({
                    "mp4_review_id": result.get("review_id"), "title": result.get("title") or topic,
                    "channel": conf["key"], "channel_name": conf["name"],
                    "duration_sec": round(result.get("duration") or 0, 2),
                    "video_url": result.get("video_url") or "",
                    "gate": _meeting_record((result.get("job") or {}).get("meeting") or {}),
                    "auto_fit": result.get("auto_fit") or {},
                })
                continue
            if result.get("reason") == "meeting_blocked":
                meeting = result.get("meeting") or {}
                fclass = result.get("failure_class") or "deterministic"
                if fclass == "transient":     # 판정 불가(unavailable) — 반려 금지, 재시도 대상으로
                    transient.append({"channel": conf["key"], "channel_name": conf["name"], "topic": topic[:120],
                                      "cause": result.get("fail_cause") or "meeting_unavailable",
                                      "failure_class": "transient", "task_id": task_id,
                                      "reasons": [str(r)[:200] for r in (meeting.get("reasons") or []) if str(r).strip()][:5]})
                    continue
                reasons = [str(r)[:200] for r in (meeting.get("reasons") or []) if str(r).strip()][:5]
                blocked.append({"channel": conf["key"], "channel_name": conf["name"], "topic": topic[:120],
                                "reasons": reasons, "task_id": task_id,
                                "cause": "meeting_blocked", "failure_class": "deterministic",
                                "gate": _meeting_record(meeting)})
                _meeting_alert(db, f"🚫 [제작회의 차단] {conf['name']} · {topic[:60]} — {'; '.join(reasons)[:200]}")
                if task_id:   # 반려된 소재는 다시 집히지 않게 rejected 로 남긴다
                    db.q(f"update public.tasks set status = 'rejected', updated_at = now() "
                         f"where id = {lit(task_id)}::uuid and status = 'pending'")
                continue
            verdict = result.get("verdict") or {}
            fclass = result.get("failure_class") or "deterministic"
            cause = result.get("fail_cause") or result.get("reason") or "unknown"
            purge_failed_rendered(result)
            item = {"channel": conf["key"], "channel_name": conf["name"], "topic": topic[:120],
                    "reason": f"마크 1차 검수 불합격({verdict.get('overall') or 'fail'})",
                    "cause": cause, "failure_class": fclass,
                    "fatal_defects": _fatal_list(verdict),
                    "summary": str(verdict.get("summary") or "")[:200]}
            (transient if fclass == "transient" else skipped).append(item)
            if fclass != "transient" and cause in ("empty_cut", "no_concrete_number"):
                if task_id:
                    db.q(f"update public.tasks set status = 'rejected', updated_at = now() "
                         f"where id = {lit(task_id)}::uuid and status = 'pending'")
                _meeting_alert(db, f"🚫 [품질 폐기] {conf['name']} · {topic[:60]} — {item.get('summary', '')[:160]}")

    if produced:
        first = produced[0]
        note = (f"A1 제작 → 마크 1차 시청각 검수 pass → 승인 대기(pending) 등록 {len(produced)}편 · "
                f"{first['title'][:60]} · {first['duration_sec']}초 · review #{str(first['mp4_review_id'])[:8]}")
        if skipped or blocked:
            note += f" · 건너뜀 {len(skipped) + len(blocked)}건"
        return {"status": "partial" if (skipped or blocked) else "done", "note": note,
                "link": first.get("video_url") or "",
                "evidence": {"produced": len(produced), "reviews": produced, "slot_key": slot_key,
                             "gate": first.get("gate") or {}, "skipped": skipped + blocked,
                             "auto_fit": first.get("auto_fit") or {}}}
    if pending and not produced and not transient and not blocked and not substitute_exhausted:
        # 2027-01-02 FLOW — AI 클립 도착 대기(await_clip): 실패·소재 소진 아님 · transient 냉각 0 · 같은 job_id 멱등
        p0 = pending[0]
        return {"status": "partial",
                "note": f"AI 클립 대기(flow_await_clip) — {p0.get('channel_name') or ''} · {str(p0.get('topic') or '')[:50]} · "
                        f"job {p0.get('job_id') or ''} (도착 시 자동 조립 · 미통과 컷은 0원 모션)",
                "link": "",
                "evidence": {"flow_await_clip": True, "failure_class": "pending", "fail_cause": "flow_await_clip",
                             "awaiting": pending, "produced": 0, "slot_key": slot_key, "skipped": skipped}}
    if transient:
        t = transient[0]
        return {"status": "partial", "link": "",
                "note": f"제작 실패(자동 재시도 대상) — {t.get('cause') or 'transient'} · {str(t.get('topic') or '')[:60]}",
                "evidence": {"produced": 0, "slot_key": slot_key, "failure_class": "transient",
                             "fail_cause": t.get("cause") or "transient",
                             "skipped": transient + blocked + skipped}}
    if blocked:
        b = blocked[0]
        reason_text = "; ".join(b.get("reasons") or [])[:300] or "제작회의 기준 미달"
        return {"status": "skipped", "note": f"🚫 제작회의 차단 — {reason_text[:400]}", "link": "",
                "evidence": {"blocked": True, "gate": b.get("gate") or {}, "rendered": False,
                             "channel": b["channel"], "channel_name": b["channel_name"],
                             "topic": b.get("topic") or "", "slot_key": slot_key,
                             "failure_class": "deterministic", "fail_cause": "meeting_blocked",
                             "skipped": blocked + skipped}}
    if not produced and not skipped and not blocked and not transient and retry_slots:
        # 2026-12-28 WQ-2: 편집 문제로 같은 상품 재제작 슬롯으로 넘어간 실행 — '소재 없음'으로 잘못 적어 슬롯을 멈추지 않는다
        return {"status": "skipped",
                "note": "재제작 슬롯으로 이관 — 같은 상품 재제작 예약 (" + ", ".join(retry_slots) + ")",
                "link": "", "evidence": {"cabinet_edit_retry": True, "retry_slots": retry_slots,
                                         "slot_key": slot_key, "produced": 0}}
    excluded_only = bool(skipped) and all(str(x.get("channel") or "") in AUTO_SOURCE_EXCLUDED for x in skipped)
    if excluded_only and not produced and not transient and not blocked and not substitute_exhausted:
        return {"status": "done", "note": "자동 수집 제외 채널 — 정상 건너뜀", "link": "",
                "evidence": {"auto_source_excluded": True, "slot_key": slot_key, "skipped": skipped}}
    if substitute_exhausted:
        # 2027-01-01 R-3 — 대체 소진(또는 circuit breaker) 종료 — '소재 없음 + pause_slot' 반환 폐지
        s0 = substitute_exhausted[0]
        tried_items = [t for x in substitute_exhausted for t in (x.get("tried") or [])]
        breaker = any(x.get("breaker") for x in substitute_exhausted)
        cause_txt = "; ".join(f"{t.get('topic', '')[:24]}({t.get('cause')})" for t in tried_items[:4])[:240]
        if breaker:
            note = (f"⚠️ [대체 루프 중단 — 시스템 의심] {s0.get('channel_name')} — 같은 사유 연속 "
                    f"{SUBSTITUTE_BREAKER_STREAK}건({s0.get('cause')}) → 재고 소진 방지 중단 · 시도 {len(tried_items)}건 · "
                    "긴급 확인 필요")
        else:
            note = (f"⚠️ [대체 소진] {s0.get('channel_name')} — 시도 {len(tried_items)}건 전부 불합격({cause_txt}) · "
                    "재고 0 → 뮤즈 긴급 입고 요청 대상")
        return {"status": "blocked_substitute", "note": note[:1200], "link": "",
                "evidence": {"substitute_exhausted": True, "system_suspect": bool(breaker),
                             "tried": tried_items, "next": "urgent_restock", "slot_key": slot_key,
                             "channel": s0.get("channel"), "channel_name": s0.get("channel_name"),
                             "fail_cause": s0.get("cause") or "",
                             "skipped": skipped + blocked + transient}}
    cabinet_empty_only = (bool(skipped) and not produced and not transient and not blocked
                          and all(x.get("cabinet_empty") for x in skipped))
    if cabinet_empty_only:
        # 2026-12-23 A: 빈 캐비넷은 소재 소진(no_material)이 아니다 — 슬롯 중지 없이 09:30 점검 알림에 맡긴다
        return {"status": "skipped", "note": "캐비넷 대기 상품 없음 — 재고 0건 알림은 09:30 점검 몫입니다", "link": "",
                "evidence": {"cabinet_empty": True, "slot_key": slot_key, "skipped": skipped}}
    return {"status": "skipped", "note": "소재 없음 — [영상제작] 대기 소재가 없습니다", "link": "",
            "evidence": {"no_material": True, "pause_slot": True, "slot_key": slot_key, "skipped": skipped}}


# ====================================================================== 등대·벡터 상품 쇼츠 23:00 트랙 (2026-12-19 #58085·#58097)
SHOP23_PREFIX = "[쇼핑쇼츠]"


def _shop23_queue_task(db) -> dict:
    """상품 쇼츠 대기열 1건 — public.tasks 의 pending '[쇼핑쇼츠] <채널명> — <주제>' (가장 오래된 것)."""
    rows = _rows(db, f"""
    select coalesce(json_agg(row_to_json(t)), '[]'::json) as rows from (
      select id::text as id, title, coalesce(description,'') as description, created_at::text as created_at
      from public.tasks
      where status = 'pending' and title like {lit(SHOP23_PREFIX + " %")}
      order by created_at asc limit 1) t
    """)
    return rows[0] if rows else {}


def run_shop23_production(db, slot: dict, slot_key: str, run_date: str) -> dict:
    """shop23-produce-1030 — [쇼핑쇼츠] 대기열 1건을 A1 파이프라인으로 제작한다.

    · publish_track='shop23' → 제작회의 게이트·마크 1차 검수·mp4_reviews pending(대표님 승인 대기) 기존 흐름 그대로
    · 대표님 승인(approved) 뒤 mw_a1_followup → mw_upload.upload_review 가 next_shop23_publish_at 로
      매일 23:00 의 가장 이른 빈 슬롯(하루 1편)을 publishAt 으로 예약한다.
    """
    task = _shop23_queue_task(db)
    if not task:
        return {"status": "skipped", "note": "상품 쇼츠 대기열 없음 — [쇼핑쇼츠] pending 대기 소재 0건", "link": "",
                "evidence": {"no_material": True, "shop23": True, "slot_key": slot_key}}
    raw = str(task.get("title") or "")
    text = raw.replace(SHOP23_PREFIX, "", 1).strip()
    name, sep, topic = text.partition(" — ")
    if not sep:
        name, topic = "", text
    conf = _channel(name.strip() or "vector")
    task_id = str(task.get("id") or "")
    if conf["key"] not in SHOP23_CHANNELS:
        if task_id:
            db.q(f"update public.tasks set status = 'rejected', updated_at = now() where id = {lit(task_id)}::uuid")
        return {"status": "skipped",
                "note": f"상품 쇼츠 대기열 채널 오류 — '{name.strip()}' (등대지기·벡터만 허용) · task #{task_id[:8]} 제외",
                "link": "", "evidence": {"shop23": True, "bad_channel": conf["key"], "task_id": task_id}}
    memo = str(task.get("description") or "")
    job = {
        "slot_key": slot_key, "run_date": run_date, "slot_title": slot.get("title") or "",
        "slot_start_min": slot.get("start_min"),
        "channel": conf["key"], "channel_name": conf["name"], "topic": topic.strip(),
        "memo": memo, "link": "", "task_id": task_id,
        "description": memo, "source": "shop23", "publish_track": "shop23",
    }
    log("INFO", f"A1 상품 쇼츠(23시) 제작 {slot_key} · {conf['name']} · {topic[:50]} (task #{task_id[:8]})")
    result = produce_video(db, job)
    if result.get("ok"):
        if task_id:
            db.q(f"update public.tasks set status = 'completed', updated_at = now() where id = {lit(task_id)}::uuid")
        item = {"mp4_review_id": result.get("review_id"), "title": result.get("title") or topic,
                "channel": conf["key"], "channel_name": conf["name"],
                "duration_sec": round(result.get("duration") or 0, 2),
                "video_url": result.get("video_url") or "", "publish_track": "shop23",
                "auto_fit": result.get("auto_fit") or {}}
        gate = (result.get("job") or {}).get("meeting") or {}
        return {"status": "done",
                "note": (f"A1 상품 쇼츠 제작 → 마크 1차 검수 pass → 승인 대기(pending) · {item['title'][:60]} · "
                         f"{item['duration_sec']}초 · review #{str(item['mp4_review_id'])[:8]} · 승인 후 23:00 예약 공개"),
                "link": item["video_url"],
                "evidence": {"produced": 1, "reviews": [item], "slot_key": slot_key, "publish_track": "shop23",
                             "gate": _meeting_record(gate), "auto_fit": item.get("auto_fit") or {}}}
    if result.get("reason") == "meeting_blocked":
        meeting = result.get("meeting") or {}
        reasons = [str(r)[:200] for r in (meeting.get("reasons") or []) if str(r).strip()][:5]
        fclass = result.get("failure_class") or "deterministic"
        if fclass == "transient":          # 판정 불가(unavailable) — task pending 유지, 재시도 대상
            return {"status": "partial", "link": "",
                    "note": f"제작회의 판정 불가(자동 재시도 대상) — {'; '.join(reasons)[:200]}",
                    "evidence": {"blocked": True, "failure_class": "transient",
                                 "fail_cause": result.get("fail_cause") or "meeting_unavailable",
                                 "gate": _meeting_record(meeting),
                                 "channel": conf["key"], "channel_name": conf["name"], "topic": topic[:150],
                                 "slot_key": slot_key, "rendered": False, "task_id": task_id, "publish_track": "shop23"}}
        _meeting_alert(db, f"🚫 [제작회의 차단] {conf['name']} · {topic[:60]} — {'; '.join(reasons)[:200]}")
        if task_id:
            db.q(f"update public.tasks set status = 'rejected', updated_at = now() "
                 f"where id = {lit(task_id)}::uuid and status = 'pending'")
            detail_check = (meeting.get("checks") or {}).get("product_detail") or {}
            if detail_check and not detail_check.get("pass"):
                try:
                    db.q("insert into public.tasks (title, description, status, assignee, created_by) values ("
                         + lit("[소싱 보완] " + topic[:60] + " — 상품 상세 full 보완") + ", "
                         + lit("shop23 제작회의 반려: " + str(detail_check.get("reason") or "")[:300]
                               + " · 제작 대기열 task #" + task_id[:8] + " 반려 · commerce_products 의 detail_status 를 full(실물 이미지 · specs · selling_points)로 보완해 주세요.") + ", "
                         + "'pending', '모아', (select representative_user_id from app_private.settings where singleton))")
                except Exception as error:  # noqa: BLE001
                    log("WARN", f"소싱 보완 태스크 회송 실패: {str(error)[:120]}")
        return {"status": "skipped", "note": f"🚫 제작회의 차단 — {'; '.join(reasons)[:400]}", "link": "",
                "evidence": {"blocked": True, "failure_class": "deterministic", "fail_cause": "meeting_blocked",
                             "gate": _meeting_record(meeting),
                             "channel": conf["key"], "channel_name": conf["name"], "topic": topic[:150],
                             "slot_key": slot_key, "rendered": False, "task_id": task_id, "publish_track": "shop23"}}
    verdict = result.get("verdict") or {}
    gate = (result.get("job") or {}).get("meeting") or {}
    purged = purge_failed_rendered(result)
    return {"status": "partial",
            "note": (f"마크 1차 검수 불합격({verdict.get('overall')}) — {str(verdict.get('summary') or '')[:200]} · "
                     "승인 대기로 올리지 않음"),
            "link": result.get("video_url") or "",
            "evidence": {"mp4_review_id": "", "purged": purged, "mark_overall": verdict.get("overall") or "fail",
                         "mark_model": verdict.get("model") or "", "video_url": result.get("video_url") or "",
                         "duration_sec": round(result.get("duration") or 0, 2), "channel": conf["key"],
                         "slot_key": slot_key, "mark_failed": True, "publish_track": "shop23",
                         "failure_class": result.get("failure_class") or "deterministic",
                         "fail_cause": result.get("fail_cause") or result.get("reason") or "unknown",
                         "gate": _meeting_record(gate), "auto_fit": result.get("auto_fit") or {}}}


# ====================================================================== 핸들러 진입점
def purge_failed_rendered(result: dict) -> list:
    """검수 탈락·폐기 MP4 정리(2026-12-21 대표님 지시) — Storage 객체(mp4·썸네일)와 로컬 파일을 남기지 않는다."""
    deleted = []
    res = result or {}
    for url_key in ("video_url", "thumb_url"):
        url = str(res.get(url_key) or "")
        if url and "storage/v1/object/" in url:
            key = url.split("storage/v1/object/", 1)[1].split("?", 1)[0]
            try:
                delete_from_storage(key)
                deleted.append("storage:" + key[:60])
            except Exception as error:  # noqa: BLE001
                log("WARN", "탈락 MP4 Storage 삭제 실패: " + str(error)[:160])
    mp4 = str(res.get("mp4") or res.get("file_path") or "")
    if mp4:
        try:
            p = Path(mp4)
            for q in (p, p.with_suffix(".jpg"), p.with_suffix(".png"), p.with_suffix(".srt"),
                      p.with_name(p.stem + "-thumb.jpg")):
                if q.is_file():
                    q.unlink()
                    deleted.append(q.name)
        except Exception as error:  # noqa: BLE001
            log("WARN", "탈락 MP4 로컬 삭제 실패: " + str(error)[:160])
    return deleted


def run_production(db, slot: dict, slot_key: str, run_date: str) -> dict:
    """mw_routine_handlers.handle_produce → W1 슬롯 1건을 영상 1편으로."""
    detail = slot.get("detail") or {}
    # 2026-12-26 정상 운영 — 일일 목표 가드: 오늘 이미 채운 채널(채널당 2편)은 만들지 않는다(과다 생성·중복 방지)
    if detail.get("daily_target_guard"):
        try:
            from mw_daily_target import CHANNEL_NAMES, reached, target_for, target_map
            _gch = str(detail.get("channel") or "").strip()
            if not _gch and isinstance(detail.get("targets"), list) and detail["targets"]:
                _gch = str((detail["targets"][0] or {}).get("channel") or "").strip()
            if _gch and reached(db, _gch, str(run_date)[:10]):
                _tgt = target_for(_gch, target_map(db))   # 2027-01-02 STAB-1 — 쇼핑 1+1 목표(schedule_plan detail.targets) 반영
                return {"status": "skipped",
                        "note": f"일일 목표 도달 — {CHANNEL_NAMES.get(_gch, _gch)} 오늘 {_tgt}편 이미 채움(건너뜀)",
                        "link": "", "evidence": {"daily_target_reached": True, "channel": _gch,
                                                 "target": _tgt, "slot_key": slot_key}}
        except Exception as error:  # noqa: BLE001 — 가드 실패 시 기존대로 제작
            log("WARN", f"일일 목표 가드 실패 {slot_key}: {type(error).__name__}: {str(error)[:120]}")
    if detail.get("emergency"):
        _src = {}
        try:  # 2026-12-19 대표님 지시: memo·link·pre_images 가 비면 제작회의 전에 모아가 자동 1차 소싱(캐비넷 먼저)
            from mw_emergency_source import ensure_sourced, needs_source
            if needs_source(detail):
                _src = ensure_sourced(db, {**slot, "slot_key": slot_key, "detail": detail}, str(run_date or "")) or {}
                if _src.get("ok"):
                    detail = dict(detail)
                    detail["memo"] = _src.get("memo") or detail.get("memo") or ""
                    detail["link"] = _src.get("link") or detail.get("link") or ""
                    if isinstance(_src.get("fields"), dict):
                        detail.update(_src["fields"])
                    slot = {**slot, "detail": detail}
        except Exception as error:  # noqa: BLE001 - 소싱 실패해도 기존 흐름(제작회의)으로 간다
            log("WARN", f"긴급 편성 자동 1차 소싱 건너뜀 {slot_key}: {str(error)[:160]}")
        if str(_src.get("reason") or "") == "cabinet_empty":
            # 2026-12-28 WQ-3 (출고 0건 스킵): 캐비넷 출고 유효 상품 0건 — 제작회의에 진입하지 않고 즉시 건너뛴다
            log("INFO", f"긴급 편성 출고 유효 상품 0건 — 제작회의 미진입·건너뜀 {slot_key}")
            return {"status": "skipped", "note": "캐비넷 출고 유효 상품 0건 — 제작회의 미진입·건너뜀", "link": "",
                    "evidence": {"cabinet_empty": True, "meeting_skipped": True, "slot_key": slot_key,
                                 "channel": str(detail.get("channel") or ""), "reason": "cabinet_empty"}}
    if not detail.get("emergency"):
        # 2026-12-19: 계획 슬롯(01:00 night-shop-0100 · 03:00 night-nonshop-0300 및 공실 이관 슬롯)
        try:
            day = datetime.strptime(str(run_date)[:10], "%Y-%m-%d")
        except ValueError:
            day = datetime.now(KST)
        targets = plan_slot_channels(slot, slot_key, day)
        if targets:
            return _run_planned_production(db, slot, slot_key, run_date, targets)
    job = job_from_slot(db, slot, slot_key, run_date)
    if not job.get("channel"):
        # 계획 슬롯: 대기열([긴급 영상제작]/[영상제작]) 또는 01_draft 대본 JSON 에서 소재를 찾는다.
        jobs = _pending_queue_jobs(db, job)
        if jobs:
            job = jobs[0]
        else:
            drafts = _draft_scripts()
            if drafts:
                try:
                    raw = json.loads(drafts[0].read_text(encoding="utf-8"))
                    ch = _channel(raw.get("channel") or "vector")
                    job.update({"channel": ch["key"], "channel_name": ch["name"],
                                "topic": raw.get("title") or drafts[0].stem, "source": "plan"})
                except Exception as error:  # noqa: BLE001
                    log("WARN", f"01_draft 대본 읽기 실패: {str(error)[:120]}")
            if not job.get("channel"):
                return {"status": "partial",
                        "note": "제작 대기 소재 없음 — 대기열([긴급 영상제작])·01_draft 대본이 비어 있어 이번 슬롯은 제작할 영상이 없습니다.",
                        "link": "", "evidence": {"produced": 0, "queue": 0, "drafts": len(drafts)}}

    try:
        result = produce_video(db, job)
    except Exception as error:  # noqa: BLE001
        log("ERROR", f"A1 제작 실패 {slot_key}: {type(error).__name__}: {str(error)[:200]}")
        raise

    if result.get("cabinet_edit_retry"):
        _reserve_cabinet_edit_retry(db, job, slot_key)

    # ---- 제작회의 차단 → 렌더링 전 사전 차단(skipped) + 사유 기록 (2026-12-19 #56661) ----
    if not result.get("ok") and result.get("reason") == "meeting_blocked":
        meeting = result.get("meeting") or {}
        reasons = [str(r) for r in (meeting.get("reasons") or []) if str(r).strip()]
        reason_text = "; ".join(reasons)[:300] or "제작회의 기준 미달"
        ch_name = job.get("channel_name") or _channel(job.get("channel") or "vector")["name"]
        topic = str(job.get("topic") or job.get("slot_title") or "").strip()
        _meeting_alert(db, f"🚫 [제작회의 차단] {ch_name} · {topic[:60]} — {reason_text[:200]}")
        log("INFO", f"제작회의 차단 기록 {slot_key} — {reason_text[:160]}")
        return {"status": "skipped", "note": f"🚫 제작회의 차단 — {reason_text[:400]}", "link": "",
                "evidence": {"blocked": True, "gate": meeting, "channel": job.get("channel") or "",
                             "channel_name": ch_name, "slot_key": slot_key, "topic": topic[:150],
                             "failure_class": result.get("failure_class") or "deterministic",
                             "fail_cause": result.get("fail_cause") or "meeting_blocked",
                             "reason": reason_text, "rendered": False}}

    # 2026-12-20 품질 규칙 — 빈 컷 폐기·구체 수치 차단(deterministic) → 재시도 없이 skipped + 알림
    if not result.get("ok") and result.get("reason") in ("empty_cut", "no_concrete_number"):
        verdict = result.get("verdict") or {}
        reason_text = str(verdict.get("summary") or result.get("reason"))[:300]
        ch_name = job.get("channel_name") or _channel(job.get("channel") or "vector")["name"]
        topic = str(job.get("topic") or job.get("slot_title") or "").strip()
        purged = purge_failed_rendered(result)
        _meeting_alert(db, f"🚫 [품질 폐기] {ch_name} · {topic[:60]} — {reason_text[:200]}")
        return {"status": "skipped", "note": f"🚫 품질 폐기({result.get('reason')}) — {reason_text[:400]}", "link": "",
                "evidence": {"disposed": True, "purged": purged, "dispose_reason": result.get("reason"),
                             "channel": job.get("channel") or "", "channel_name": ch_name, "slot_key": slot_key,
                             "topic": topic[:150], "failure_class": "deterministic",
                             "fail_cause": result.get("reason"), "rendered": True}}

    if not result.get("ok"):
        verdict = result.get("verdict") or {}
        gate = (result.get("job") or {}).get("meeting") or {}
        purged = purge_failed_rendered(result)
        return {"status": "partial",
                "note": f"마크 1차 검수 불합격({verdict.get('overall')}) — {str(verdict.get('summary') or '')[:200]} · 승인 대기로 올리지 않음",
                "link": result.get("video_url") or "",
                "evidence": {"mp4_review_id": "", "purged": purged, "mark_overall": verdict.get("overall") or "fail",
                             "mark_model": verdict.get("model") or "",
                             "fatal_defects": _fatal_list(verdict),
                             "video_url": result.get("video_url") or "",
                             "duration_sec": round(result.get("duration") or 0, 2), "channel": job.get("channel") or "",
                             "slot_key": slot_key, "mark_failed": True,
                             "failure_class": result.get("failure_class") or "deterministic",
                             "fail_cause": result.get("fail_cause") or result.get("reason") or "unknown",
                             "gate": _meeting_record(gate), "auto_fit": result.get("auto_fit") or {}}}

    verdict = result["verdict"]
    gate = (result.get("job") or {}).get("meeting") or {}
    note = (f"A1 제작 → 마크 1차 시청각 검수 {verdict.get('overall')} → 승인 대기(pending) 등록 · "
            f"{result['title'][:60]} · {result['duration']:.1f}초 · review #{result['review_id'][:8]}")
    return {"status": "done", "note": note, "link": result["video_url"] or "",
            "evidence": {"mp4_review_id": result["review_id"], "video_url": result["video_url"],
                         "thumb_url": result.get("thumb_url") or "", "mark_overall": verdict.get("overall"), "mark_model": verdict.get("model"),
                         "duration_sec": round(result["duration"], 2), "channel": result["job"].get("channel"),
                         "slot_key": slot_key, "title": result["title"], "file_path": result["file_path"],
                         "auto_fit": result.get("auto_fit") or {}, "gate": _meeting_record(gate)}}
