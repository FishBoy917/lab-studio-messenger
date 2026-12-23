# -*- coding: utf-8 -*-
"""mw_photo_pool.py — 비쇼핑 뉴스 2채널(등대지기·벡터 라이더 랩) 인물 사진 풀 자동 생성·검수·적재 (2026-12-24 N12)

대표님 확정 결정 6 — "사람 수동 제공 없음". 서버가 무료 Pollinations 로 미리 만들고, 마크 Vision 4문항+품질로
검수해 통과분만 pool/<채널>/<tag>.jpg 로 자동 적재한다(N8a 가 인물 장면에 우선 사용).

· 순서 고정 — ① Pollinations 생성(원본 실측 557×1057) ② 상단 정렬 크롭 + 1080×1920 업스케일(Lanczos)
  ③ 최종 1080×1920 파일로 마크 Vision 4문항+품질 판정 ④ 통과분만 적재. 원본 최소 폭 550·높이 1000 미만은 폐기.
· 풀 최소치 PHOTO_POOL_MIN(기본 2장: lighthouse 시니어 인물 · vector 헬멧 라이더) — 부족하면 60초 주기로 1장씩 생성.
· PHOTO_POOL_PAUSED 기본 0(켜짐) — 배포 즉시 자동 기동, 1이면 쉼. mw_mode.routines_paused()면 쉼(개발 모드).
· 마크 Vision 우선순위 ① 최종 검수 audit_video ② 뉴스 판독 ③ 사진 풀 — 하루 채널당 생성 6회·Vision 6회(총 12회).
  429·한도 부족이 보이면 그날 풀 Vision 은 쉬고(photo_pool_vision_paused) 다음 날 재개.
· 402 면 그 간격만큼 대기(cooldown_until) 후 다음 사이클. 제작 슬롯 실행 중이면 1장도 생성하지 않는다(직렬 잠금).
· 회전 — used_count 최소 → last_used_at 가장 오래된 순.

연결: mw_routines.start_loop → start_loop(db) · mw_a1_images._pool_apply → pick/mark_used/ensure_one
"""
from __future__ import annotations

import io
import json
import os
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from mw_core import KST, STATE_DIR, log
from mw_channel_config import news_visual_mode

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None  # type: ignore

VIDEO_ROOT = Path(os.environ.get("LAB_VIDEO_ROOT") or r"D:\LabStudio\videos")
POOL_DIR = VIDEO_ROOT / "assets" / "pool"
STATE_NAME = "photo_pool_state.json"
UA = {"User-Agent": "lab-studio-photo-pool/1.0 (fishboy917@gmail.com)"}
GEN_URL = "https://image.pollinations.ai/prompt/"
GEN_W, GEN_H = 1080, 2048
W, H = 1080, 1920
POLL_SECONDS = max(10, int(os.environ.get("PHOTO_POOL_POLL", "60") or 60))
DAILY_GEN_MAX = max(1, int(os.environ.get("PHOTO_POOL_DAILY_GEN_MAX", "6") or 6))
DAILY_VISION_MAX = max(1, int(os.environ.get("PHOTO_POOL_DAILY_VISION_MAX", "6") or 6))
MIN_SRC_W, MIN_SRC_H = 550, 1000
GEMINI_IMAGE_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite")

PHOTO_POOL_MIN = {"lighthouse": int(os.environ.get("PHOTO_POOL_MIN", "2") or 2),
                  "vector": int(os.environ.get("PHOTO_POOL_MIN", "2") or 2)}

PROMPTS = {
    "lighthouse": [
        "realistic photo of a Korean woman in her 70s sitting in a bright living room, warm daylight, natural face, looking at camera, no text, no letters, no logo, no watermark, no signboard, no license plate",
        "realistic photo of a Korean man in his 70s at home in a bright living room, warm daylight, natural face, no text, no letters, no logo, no watermark, no signboard, no license plate",
        "realistic photo of a Korean senior couple in their 70s at home, bright living room, warm daylight, no text, no letters, no logo, no watermark, no signboard",
        "realistic photo of a Korean woman in her 60s near a sunlit kitchen window at home, natural face, no text, no letters, no logo, no watermark, no signboard",
    ],
    "vector": [
        "realistic photo of a delivery rider wearing a black helmet with a delivery box on a scooter on a Korean city street, daylight, no text, no letters, no logo, no watermark, no license plate",
        "realistic photo of a delivery rider in a black helmet standing beside a scooter on a Korean city street, daylight, no text, no letters, no logo, no watermark, no license plate",
        "realistic photo of a delivery rider in a black helmet riding a scooter on a Korean city street, daylight, no text, no letters, no logo, no watermark, no license plate",
        "realistic photo of a delivery rider in a black helmet with a delivery backpack on a Korean street, daylight, no text, no letters, no logo, no watermark, no license plate",
    ],
}
TAG_PREFIX = {"lighthouse": "lighthouse_senior", "vector": "vector_rider"}
VISION_PERSONA = "너는 Lab Studio '마크' — 이미지 검수자다. 사진 1장을 보고 JSON 객체 하나로만 답한다."

_LOOP = {"thread": None}
_LOCK = threading.Lock()


def _now(now=None) -> datetime:
    if now is None:
        return datetime.now(KST)
    if isinstance(now, str):
        try:
            return datetime.fromisoformat(now.replace("Z", "+00:00")).astimezone(KST)
        except ValueError:
            return datetime.now(KST)
    if now.tzinfo is None:
        return now.replace(tzinfo=KST)
    return now.astimezone(KST)


def _env(name, default=""):
    return str(os.environ.get(name, default) or default).strip()


def _paused() -> bool:
    """PHOTO_POOL_PAUSED 기본 0(켜짐) — 1이면 쉼. 2026-12-24 A안: NEWS_VISUAL_MODE 가 photo_mixed 가 아니면(card_only 기본) 쉼."""
    if news_visual_mode() != "photo_mixed":
        return True
    return _env("PHOTO_POOL_PAUSED", "0").lower() in ("1", "true", "yes", "on")


def pool_dir(channel: str) -> Path:
    return POOL_DIR / str(channel or "")


def pool_json_path(channel: str) -> Path:
    return pool_dir(channel) / "pool.json"


def _state_path() -> Path:
    return Path(STATE_DIR) / STATE_NAME


def _load_state() -> dict:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    try:
        _state_path().parent.mkdir(parents=True, exist_ok=True)
        tmp = _state_path().with_name(_state_path().name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, _state_path())
    except OSError as err:  # noqa: BLE001
        log("WARN", f"사진 풀 상태 저장 실패: {str(err)[:120]}")


def _today_state(state: dict, today: str) -> dict:
    if state.get("date") != today:
        state.clear()
        state["date"] = today
        state["gen"] = {}
        state["vision"] = {}
    state.setdefault("gen", {})
    state.setdefault("vision", {})
    return state


# ---------------------------------------------------------------- pool.json
def load_pool(channel: str) -> dict:
    try:
        data = json.loads(pool_json_path(channel).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"channel": channel, "items": []}


def save_pool(channel: str, data: dict) -> None:
    try:
        d = pool_dir(channel)
        d.mkdir(parents=True, exist_ok=True)
        p = pool_json_path(channel)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)
    except OSError as err:  # noqa: BLE001
        log("WARN", f"사진 풀 메타 저장 실패({channel}): {str(err)[:120]}")


def _with_path(channel: str, item: dict) -> dict:
    out = dict(item)
    out["path"] = str(pool_dir(channel) / (str(item.get("file") or (str(item.get("tag") or "") + ".jpg"))))
    return out


def usable(channel: str) -> list:
    """적재된 풀 항목 중 파일이 실제로 있는 것."""
    items = []
    for it in (load_pool(channel).get("items") or []):
        if not isinstance(it, dict):
            continue
        p = pool_dir(channel) / str(it.get("file") or (str(it.get("tag") or "") + ".jpg"))
        if p.is_file() and p.stat().st_size >= 4000:
            items.append(_with_path(channel, it))
    return items


def pick(channel: str, wanted_tag: str = "", taken=None):
    """풀에서 1장 — wanted_tag(재사용·지정) 우선, 없으면 LRU(used_count 최소 → last_used_at 오래된 순)."""
    taken = set(taken or [])
    items = usable(channel)
    if not items:
        return None
    wanted_tag = str(wanted_tag or "").strip()
    if wanted_tag:
        for it in items:
            if str(it.get("tag") or "") == wanted_tag:
                return it
        return None
    cand = [it for it in items if str(it.get("tag") or "") not in taken] or items
    cand.sort(key=lambda it: (int(it.get("used_count") or 0), str(it.get("last_used_at") or "")))
    return cand[0]


def mark_used(channel: str, tag: str) -> None:
    tag = str(tag or "").strip()
    if not tag:
        return
    data = load_pool(channel)
    changed = False
    for it in data.get("items") or []:
        if isinstance(it, dict) and str(it.get("tag") or "") == tag:
            it["used_count"] = int(it.get("used_count") or 0) + 1
            it["last_used_at"] = _now().isoformat(timespec="seconds")
            changed = True
            break
    if changed:
        save_pool(channel, data)


# ---------------------------------------------------------------- 생성·업스케일·Vision
def _fetch_pollinations(prompt: str, seed: int, timeout: int = 90):
    """Pollinations 무료 생성 → 원본 이미지 bytes(실패 시 예외/None). 402·429 면 예외 코드 표시."""
    q = urllib.parse.quote(prompt, safe="")
    url = f"{GEN_URL}{q}?width={GEN_W}&height={GEN_H}&seed={seed}"
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    if len(raw) < 8000:
        raise ValueError("응답 이미지가 너무 작음")
    return raw


def _crop_upscale(raw: bytes, out_path: Path) -> tuple[int, int]:
    """원본 → 상단 정렬 크롭(9:16) + 1080×1920 업스케일(Lanczos). 원본 (w, h) 반환. 기준 미달이면 ValueError."""
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    sw, sh = im.size
    if sw < MIN_SRC_W or sh < MIN_SRC_H:
        raise ValueError(f"원본 해상도 미달 {sw}x{sh} (< {MIN_SRC_W}x{MIN_SRC_H})")
    target_h = min(sh, int(round(sw * H / W)))
    crop = im.crop((0, 0, sw, target_h))          # 상단 정렬 — 하단 워터마크·여백 제거
    final = crop.resize((W, H), Image.LANCZOS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    final.save(out_path, "JPEG", quality=92, optimize=True)
    return sw, sh


def _json_from(text: str) -> dict:
    t = str(text or "").strip()
    s, e = t.find("{"), t.rfind("}")
    if s < 0 or e <= s:
        return {}
    try:
        obj = json.loads(t[s:e + 1])
    except ValueError:
        return {}
    return obj if isinstance(obj, dict) else {}


def vision_check(path, channel: str, log_fn=None) -> dict:
    """마크 Vision 4문항+품질 — 실사·인물·글자/워터마크 없음·손/얼굴 기형 없음 + quality=good 이면 ok."""
    who = "50~70대 한국 시니어" if channel == "lighthouse" else "검은 헬멧을 쓴 배달 라이더"
    prompt = (
        f"이 이미지는 '{who}' 인물 사진 풀 후보(세로 1080x1920)다. 아래 4문항+품질을 JSON 객체 하나로만 답해라(설명 금지):\n"
        '{"real_photo": true, "person_ok": true, "no_text": true, "no_deformity": true, "quality": "good"}\n'
        "· real_photo: 실사 사진인가(그림·일러스트·3D·합성 느낌이면 false)\n"
        f"· person_ok: {who} 인물이 보이는가\n"
        "· no_text: 글자·로고·워터마크·간판·번호판이 없는가\n"
        "· no_deformity: 손·얼굴 기형이 없는가\n"
        "· quality: good | blurry | broken | deformed"
    )
    try:
        from mw_gemini import call_gemini_images, gemini_key
    except Exception as err:  # noqa: BLE001
        return {"ok": False, "quality": "error", "answers": {}, "error": str(err)[:120]}
    last = ""
    for model in GEMINI_IMAGE_MODELS:
        try:
            text = call_gemini_images(model, VISION_PERSONA, prompt, [str(path)], timeout=60, key=gemini_key("mark"))
            obj = _json_from(text)
            answers = {k: bool(obj.get(k)) for k in ("real_photo", "person_ok", "no_text", "no_deformity")}
            quality = str(obj.get("quality") or "").strip().lower() or "unknown"
            ok = all(answers.values()) and quality == "good"
            return {"ok": ok, "quality": quality, "answers": answers}
        except Exception as err:  # noqa: BLE001
            last = str(err)[:160]
            low = last.lower()
            if "429" in low or "quota" in low or "한도" in last:
                _pause_vision_today()
                break
    return {"ok": False, "quality": "error", "answers": {}, "error": last}


def _pause_vision_today() -> None:
    st = _load_state()
    today = _now().date().isoformat()
    _today_state(st, today)
    st["vision_paused"] = True
    st["vision_paused_at"] = _now().isoformat(timespec="seconds")
    _save_state(st)
    log("WARN", "사진 풀 Vision 오늘 쉼 — 마크 키 한도 부족(최종 검수·판독 우선)")


def _next_tag(channel: str, data: dict) -> str:
    used = {str(it.get("tag") or "") for it in (data.get("items") or []) if isinstance(it, dict)}
    prefix = TAG_PREFIX.get(channel, channel + "_photo")
    for letter in "abcdefgh":
        tag = f"{prefix}_{letter}"
        if tag not in used:
            return tag
    n = len(used) + 1
    while f"{prefix}_{n}" in used:
        n += 1
    return f"{prefix}_{n}"


def generate_one(channel: str, now=None, log_fn=None):
    """1장 생성 → 크롭·업스케일 → Vision → 통과분만 pool/<채널>/<tag>.jpg 적재. 성공 시 item dict, 아니면 None."""
    now = _now(now)
    today = now.date().isoformat()
    channel = str(channel or "").strip()
    if channel not in PROMPTS or Image is None:
        return None
    with _LOCK:
        st = _load_state()
        _today_state(st, today)
        if st.get("vision_paused"):
            return None
        cd = str(st.get("cooldown_until") or "")
        if cd:
            try:
                if now < _now(cd):
                    return None
            except Exception:  # noqa: BLE001
                pass
        gen_n = int((st.get("gen") or {}).get(channel) or 0)
        vis_n = int((st.get("vision") or {}).get(channel) or 0)
        if gen_n >= DAILY_GEN_MAX or vis_n >= DAILY_VISION_MAX:
            return None
        if sum(int(v or 0) for v in (st.get("vision") or {}).values()) >= DAILY_VISION_MAX * 2:
            return None
        data = load_pool(channel)
        tag = _next_tag(channel, data)
        variants = PROMPTS[channel]
        idx = ("abcdefgh".find(tag[-1]) if tag[-1] in "abcdefgh" else 0) % len(variants)
        prompt = variants[idx]
        seed = random.randint(1, 999_999)
        st["gen"][channel] = gen_n + 1
        _save_state(st)
    tmp_dir = pool_dir(channel) / "_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    raw_path = tmp_dir / f"{tag}_raw.jpg"
    final_tmp = tmp_dir / f"{tag}_final.jpg"
    try:
        raw = _fetch_pollinations(prompt, seed)
    except urllib.error.HTTPError as err:  # noqa: BLE001
        if err.code in (402, 429, 503):
            st = _load_state()
            _today_state(st, today)
            st["cooldown_until"] = datetime.fromtimestamp(now.timestamp() + 60, KST).isoformat(timespec="seconds")
            _save_state(st)
        log("WARN", f"사진 풀 생성 HTTP {err.code} ({channel}) — 다음 사이클로")
        return None
    except Exception as err:  # noqa: BLE001
        log("WARN", f"사진 풀 생성 실패({channel}): {str(err)[:120]}")
        return None
    try:
        raw_path.write_bytes(raw)
        sw, sh = _crop_upscale(raw, final_tmp)
    except Exception as err:  # noqa: BLE001
        log("WARN", f"사진 풀 크롭·해상도 폐기({channel}): {str(err)[:120]}")
        for p in (raw_path, final_tmp):
            try:
                p.unlink()
            except OSError:
                pass
        return None
    vision = vision_check(final_tmp, channel, log_fn=log_fn)
    st = _load_state()
    _today_state(st, today)
    st["vision"][channel] = int((st.get("vision") or {}).get(channel) or 0) + 1
    _save_state(st)
    for p in (raw_path,):
        try:
            p.unlink()
        except OSError:
            pass
    if not vision.get("ok"):
        try:
            final_tmp.unlink()
        except OSError:
            pass
        log("INFO", f"사진 풀 불합격 폐기 ({channel}) — {vision.get('quality')} {vision.get('answers')}")
        return None
    final_path = pool_dir(channel) / f"{tag}.jpg"
    try:
        os.replace(final_tmp, final_path)
    except OSError:
        try:
            final_path.write_bytes(final_tmp.read_bytes())
            final_tmp.unlink()
        except OSError:
            return None
    item = {"tag": tag, "file": f"{tag}.jpg", "origin": "ai_generated", "prompt": prompt[:300], "seed": seed,
            "created_at": now.isoformat(timespec="seconds"), "vision": vision,
            "src_w": sw, "src_h": sh, "w": W, "h": H, "used_count": 0, "last_used_at": "",
            "credit": f"AI 생성 이미지(가상 인물) · {tag}"}
    data["channel"] = channel
    data.setdefault("items", []).append(item)
    save_pool(channel, data)
    log("INFO", f"사진 풀 적재 {channel}/{tag} — 원본 {sw}x{sh} → {W}x{H} · Vision 통과")
    return _with_path(channel, item)


def ensure_one(channel: str, log_fn=None):
    """인라인 보충 1회(N8a 가 풀 0장일 때 호출) — 생성 1장 시도. 성공 시 item dict, 실패 None."""
    return generate_one(channel, log_fn=log_fn)


# ---------------------------------------------------------------- 루프
def _produce_running(db) -> bool:
    """제작 슬롯(handler=produce|shop23) 실행 중인가 — Pollinations 한도 경합 방지 직렬 잠금."""
    try:
        rows = db.q("select 1 as x from public.schedule_runs r join public.schedule_plan p on p.slot_key = r.slot_key "
                    "where r.status = 'running' and coalesce(p.detail->>'handler','') in ('produce','shop23') limit 1")
        return bool(rows)
    except Exception:  # noqa: BLE001
        return False


def _routines_paused() -> bool:
    try:
        from mw_mode import routines_paused
        return bool(routines_paused())
    except Exception:  # noqa: BLE001
        return False


def _channel_due(channel: str, st: dict) -> bool:
    """풀이 최소치 미달 + 오늘 생성·Vision 예산이 남은 채널인가."""
    if len(usable(channel)) >= int(PHOTO_POOL_MIN.get(channel, 2)):
        return False
    gen_n = int((st.get("gen") or {}).get(channel) or 0)
    vis_n = int((st.get("vision") or {}).get(channel) or 0)
    if gen_n >= DAILY_GEN_MAX or vis_n >= DAILY_VISION_MAX:
        return False
    return True


def step(db=None, now=None) -> str:
    """한 사이클 — 예산이 남고 최소치 미달인 채널을 고른다(사용 장수 ↓ → 오늘 시도 수 ↑ 순 · 한 채널이 계속 실패해도 다른 채널을 건너뛰지 않는다)."""
    if _paused():
        return "paused"
    if _routines_paused():
        return "routines_paused"
    if db is not None and _produce_running(db):
        return "produce_running"
    st = _load_state()
    today = _now(now).date().isoformat()
    _today_state(st, today)
    due = [ch for ch in ("lighthouse", "vector") if ch in PROMPTS and _channel_due(ch, st)]
    if not due:
        return "noop"
    due.sort(key=lambda ch: (len(usable(ch)), int((st.get("gen") or {}).get(ch) or 0)))
    channel = due[0]
    item = generate_one(channel, now=now)
    return ("generated:" + str(item.get("tag"))) if item else ("attempted:" + channel)


def _loop(db):
    while True:
        try:
            step(db)
        except Exception as err:  # noqa: BLE001
            log("WARN", f"사진 풀 루프 오류: {str(err)[:160]}")
        time.sleep(POLL_SECONDS)


def start_loop(db) -> None:
    """mw_routines.start_loop 에서 1회 기동 — PHOTO_POOL_PAUSED 기본 0(켜짐)이면 자동 기동."""
    if _LOOP.get("thread") is not None:
        return
    if _paused():
        log("INFO", f"사진 풀 루프 쉼(PHOTO_POOL_PAUSED=1 또는 NEWS_VISUAL_MODE={news_visual_mode()})")
        return
    thread = threading.Thread(target=_loop, args=(db,), name="photo_pool_runner", daemon=True)
    _LOOP["thread"] = thread
    thread.start()
