# -*- coding: utf-8 -*-
"""mw_a1_images.py — A1 장면별 실사/시각 이미지 소싱 (2026-12-19)

왜: shorts_assembler 는 scenes[].image 가 있으면 실사 배경 위에 자막을 그리고,
    없으면 어두운 그라데이션만 그린다(대표 지적 #56509 — "사물이 없어요").
    0원 경로로 장면마다 주제와 맞는 이미지 1장을 구해 script_json.scenes[].image 로 넘긴다.

소싱 순서 (모두 0원·키 불필요)
  1) Wikimedia Commons — 실사 사진. 사진(jpg/png) + CC0/PD/CC BY/BY-SA(NC·ND 제외) 라이선스, 출처·라이선스 기록.
  2) Pollinations image API — 무료 AI 실사풍 생성(무료 한도 45초에 1장 → 한 번만 대기·재시도).
     1080×2048 요청 → 상단 정렬 1080×1920 크롭으로 하단 워터마크 제거. nologo/model 인자는 유료(402)라 안 씀.
  3) 로컬 실사 풀 — D:\\LabStudio\\videos\\assets\\pool\\<channel>\\*.jpg (예: 오늘의 한 장 Pexels License 실사 2장).
  4) 모두 실패 → 이미지 없음(source='none') → 호출부는 기존 그라데이션으로 렌더하고 WARN 로그.

산출물: D:\\LabStudio\\videos\\03_assets\\<video_id>\\scene_0N.jpg + images.json(manifest)
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from mw_channel_config import CHANNEL_QUERIES, CHANNEL_THEME, IMAGE_POLICY, lh_news_format, news_visual_mode

try:
    from PIL import Image, ImageFilter, ImageOps, ImageStat
except Exception:  # pragma: no cover
    Image = None  # type: ignore

VIDEO_ROOT = Path(os.environ.get("LAB_VIDEO_ROOT") or r"D:\LabStudio\videos")
ASSET_ROOT = VIDEO_ROOT / "03_assets"
POOL_DIR = VIDEO_ROOT / "assets" / "pool"
UA = {"User-Agent": "lab-studio-a1/1.0 (fishboy917@gmail.com)"}


# 2027-01-02 P4 — 벡터 이미지 루프: 통과 이미지 재사용(영상+장면 해시) · 이미지 단계 10분 상한 (기본 OFF = 현행)
class ImageStageTimeout(RuntimeError):
    """이미지 단계 시간 상한(IMAGE_STAGE_MAX_MIN) 초과 — 일시 보류(transient · reason=image_stage_timeout)."""
    reason = "image_stage_timeout"


def image_reuse_key() -> str:
    """이미지 재사용 키 스위치: video(기본·현행 = 영상 id 폴더) | topic(채널+주제 폴더 · 검증 통과분만 재사용)."""
    v = str(os.environ.get("IMAGE_REUSE_KEY", "video") or "video").strip().lower()
    return "topic" if v == "topic" else "video"


def image_stage_max_min() -> int:
    """이미지 단계 시간 상한(분). 기본 0 = OFF(현행). 0보다 크면 초과 시 중단·보류(재시도 1회로 이어짐)."""
    raw = str(os.environ.get("IMAGE_STAGE_MAX_MIN", "") or "").strip()
    if not raw:
        return 0
    try:
        return max(0, int(float(raw)))
    except ValueError:
        return 0


def _topic_reuse_dir(conf: dict, topic: str) -> Path:
    """주제 재사용 폴더 — 채널+주제(상품) 해시. 다른 주제·다른 상품과 섞이지 않는다."""
    key = (conf or {}).get("key") or ""
    h = hashlib.sha1(f"{key}|{str(topic or '')}".encode("utf-8")).hexdigest()[:12]
    return ASSET_ROOT / ("t_" + h)


def _scene_hash(conf: dict, topic: str, sc: dict, i: int, prompt: str) -> str:
    """영상+장면 해시 — 같은 주제 폴더라도 장면 내용(대본·프롬프트)이 다르면 그 이미지를 재사용하지 않는다."""
    seed = json.dumps({"ch": (conf or {}).get("key") or "", "topic": str(topic or ""), "i": int(i),
                       "text": str((sc or {}).get("text") or ""), "tts": str((sc or {}).get("tts") or ""),
                       "prompt": str(prompt or "")}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]

W, H = 1080, 1920
_CROP_MODE = "pad"
POLLINATIONS = "https://image.pollinations.ai/prompt/"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"

# 한국어 주제·자막 → 영문 프롬프트 키워드 (한영 사전)
KO_EN = [
    ("수경재배", "hydroponics"), ("양액", "nutrient solution"), ("상추", "lettuce"), ("잎", "lettuce leaf"),
    ("노랗", "yellowing leaves"), ("누렇", "yellowing leaves"), ("뿌리", "white plant roots"), ("베란다", "apartment balcony"),
    ("겨울", "winter"), ("물방울", "water drops"), ("물주기", "watering plants"), ("물", "water"), ("화분", "plant pot"),
    ("씨앗", "seeds"), ("새싹", "sprout"), ("창가", "windowsill"), ("햇빛", "sunlight"), ("성장", "growing plants"),
    ("교체", "replacing solution"), ("주기", "routine"), ("온도", "thermometer"), ("습도", "humidity"),
    ("식물", "green plant"), ("채소", "vegetable"), ("흙", "soil"), ("비료", "fertilizer"), ("수확", "harvest"),
    ("재배", "growing"), ("LED", "LED grow light"), ("배달", "delivery rider"), ("라이더", "rider"),
    ("오토바이", "scooter"), ("헬멧", "helmet"), ("정산", "earnings"), ("세금", "tax"), ("보험", "insurance"),
    ("복지", "welfare"), ("연금", "pension"), ("지원금", "support grant"), ("쇼핑", "shopping"),
    ("가격", "price tag"), ("할인", "discount"), ("정리", "organizing"), ("수납", "storage box"),
    ("착시", "optical illusion"), ("그림자", "shadow"), ("체커", "checkerboard"), ("체커보드", "checkerboard"),
    ("회색", "gray squares"), ("바둑판", "checkerboard"), ("나선", "spiral illusion"), ("평행", "parallel lines illusion"),
    ("동심원", "concentric circles"),
]


def _log(log_fn, level: str, msg: str) -> None:
    if callable(log_fn):
        try:
            log_fn(level, msg)
        except Exception:  # noqa: BLE001
            pass


def _valid_image(path: Path) -> bool:
    if Image is None or not path.exists() or path.stat().st_size < 4000:
        return False
    try:
        with Image.open(path) as im:
            im = im.convert("RGB")
            if im.width < 300 or im.height < 300:
                return False
            stat = ImageStat.Stat(im.resize((48, 48)))
            return sum(stat.stddev) / 3.0 > 8.0      # 단색/빈 화면 거르기
    except Exception:  # noqa: BLE001
        return False


def _to_vertical(im: "Image.Image", crop_mode: str = "") -> "Image.Image":
    """1080×1920 세로 변환.
    crop_mode='pad_full' → 비율과 무관하게 원본 전체를 자르지 않고 비율 유지 축소해 중앙에 통째로 넣는다(빈 곳은 흐린 배경) — 상품 사진용(좌우/상하 크롭 금지) (2026-12-22 SH-1)
    crop_mode='pad'(기본) → 가로 원본(w/h>1.2)은 자르지 않고 전체를 넣고 빈 곳은 흐린 배경
    crop_mode='center' → 기존 상단 정렬 크롭(ImageOps.fit)"""
    im = im.convert("RGB")
    mode = str(crop_mode or _CROP_MODE or "pad")
    if mode == "pad_full" or (mode != "center" and im.width / max(1, im.height) > 1.2):
        bg = ImageOps.fit(im, (W, H), method=Image.LANCZOS, centering=(0.5, 0.5))
        try:
            bg = bg.filter(ImageFilter.GaussianBlur(36))
        except Exception:  # noqa: BLE001
            pass
        fg = im.copy()
        if mode == "pad_full":  # 2026-12-22 SH-1S: 작은 원본(예: 300x300)도 프레임에 맞게 비율 유지 확대(전체 보이기) — thumbnail 은 축소만 한다
            _scale = min(W / max(1, im.width), H / max(1, im.height))
            fg = im.resize((max(1, int(round(im.width * _scale))), max(1, int(round(im.height * _scale)))), Image.LANCZOS)
        else:
            fg.thumbnail((W, H), Image.LANCZOS)
        bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
        return bg
    return ImageOps.fit(im, (W, H), method=Image.LANCZOS, centering=(0.5, 0.0))


def _crop_variant(im: "Image.Image", mode: str = "") -> "Image.Image":
    """세로 1080×1920 크롭. mode='center' 중앙 56% 확대, 'periphery' 주변 62% 비교 컷."""
    base = _to_vertical(im)
    if mode not in ("center", "periphery"):
        return base
    w, h = base.size
    ratio = 0.56 if mode == "center" else 0.62
    bw, bh = int(w * ratio), int(h * ratio)
    cx, cy = (0.5, 0.5) if mode == "center" else (0.70, 0.42)
    left = max(0, min(w - bw, int(w * cx - bw / 2)))
    top = max(0, min(h - bh, int(h * cy - bh / 2)))
    return base.crop((left, top, left + bw, top + bh)).resize((W, H), Image.LANCZOS)


def _title_allowed(title: str, allow_svg: bool = False) -> bool:
    """Wikimedia 후보 확장자 — jpg/jpeg/png 공통, .svg 는 allow_svg 채널만(.gif/.webp 는 열지 않음)."""
    low = str(title or "").lower()
    if low.endswith((".jpg", ".jpeg", ".png")):
        return True
    return bool(allow_svg) and low.endswith(".svg")


def _size_ok(info: dict, title: str, allow_svg: bool = False) -> bool:
    """최소 크기(800×600) — SVG 는 원본(예 155×225) 대신 thumbwidth/thumbheight 기준으로 판정."""
    if str(title or "").lower().endswith(".svg"):
        if not allow_svg:
            return False
        return int(info.get("thumbwidth") or 0) >= 800 and int(info.get("thumbheight") or 0) >= 600
    return int(info.get("width") or 0) >= 800 and int(info.get("height") or 0) >= 600


def _commons_iiurlwidth(allow_svg: bool = False) -> str:
    """Wikimedia 썸네일 폭 — allow_svg 채널은 1080(SVG→PNG 래스터 변환), 나머지는 현행 1920 유지."""
    return "1080" if allow_svg else "1920"


def _skip_decision(title: str, used: set, mismatch: set, reuse_ok: bool = False) -> tuple[bool, bool]:
    """(건너뛸지, 재사용인지) — 불일치 이력은 항상 차단, 사용한 제목은 reuse_ok 일 때만 재사용."""
    if title in mismatch:
        return True, False
    reused = title in used
    if reused and not reuse_ok:
        return True, False
    return False, reused


SHOT_VARIANTS = (
    "wide shot, entire scene clearly visible",
    "medium close-up of the main subject",
    "detail shot from a different angle",
    "close-up with soft depth of field",
)


def build_prompt(scene: dict, conf: dict, topic: str, index: int = 0) -> str:
    """장면 1개의 영문 이미지 프롬프트. LLM image_prompt 우선, 없으면 한영 키워드 + 채널 테마."""
    ip = str(scene.get("image_prompt") or "").strip()
    base = CHANNEL_THEME.get(conf.get("key") or "", CHANNEL_THEME["gakkeum"])
    if ip:
        core = ip
    else:
        text = " ".join(str(x or "") for x in (topic, scene.get("text"), scene.get("tts")))
        hits: list[str] = []
        for ko, en in KO_EN:
            if ko.lower() in text.lower() and en not in hits:
                hits.append(en)
        if not hits:
            for ko, en in KO_EN:
                if ko.lower() in str(topic or "").lower() and en not in hits:
                    hits.append(en)
        core = (", ".join(hits[:4]) + ", " + base) if hits else base
    tail = "Photorealistic vertical photo, bright natural lighting, subject clearly visible, no text, no letters, no logo, no watermark"
    policy = (conf or {}).get("image_policy") or IMAGE_POLICY.get((conf or {}).get("key") or "", {})
    shot = SHOT_VARIANTS[index % len(SHOT_VARIANTS)]
    if policy.get("reuse_zoom_ok") and index > 0:
        shot = ("zoomed-in close-up of the center element" if index % 3 == 1
                else "wide comparison view of the surrounding elements")
    return (f"{core}. {shot}. {tail}")[:900]


def _from_pollinations(prompt: str, seed: int, out: Path) -> bool:
    """무료 Pollinations — nologo/model 파라미터는 유료(402)라 빼고, 무료 한도(45초에 1장)는 기다렸다 1회만 재시도."""
    q = urllib.parse.quote(prompt, safe="")
    url = f"{POLLINATIONS}{q}?width={W}&height=2048&seed={seed}"
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
            if len(data) < 8000:
                raise ValueError("응답 이미지가 너무 작음")
            im = Image.open(io.BytesIO(data))
            im = _to_vertical(im)
            tmp = out.with_suffix(".tmp.jpg")
            im.save(tmp, "JPEG", quality=88, optimize=True)
            if _valid_image(tmp):
                os.replace(tmp, out)
                return True
            tmp.unlink(missing_ok=True)
            raise ValueError("빈 이미지")
        except urllib.error.HTTPError as error:
            if attempt == 0 and error.code in (402, 429, 503):
                wait = 20
                try:
                    msg = error.read(400).decode("utf-8", "replace")
                    mm = __import__("re").search(r"Retry after (\d+)", msg)
                    if mm:
                        wait = min(50, int(mm.group(1)) + 2)
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(wait)
                continue
            return False
        except Exception:  # noqa: BLE001
            if attempt == 0:
                time.sleep(1.5)
    return False


def _license_ok(lic: str) -> bool:
    """CC0 · Public domain · CC BY · CC BY-SA 만 (NC·ND 제외 — 상업 채널 사용 불가)."""
    lic = str(lic or "").strip().lower()
    if "nc" in lic or "nd" in lic:
        return False
    return any(lic.startswith(x) for x in ("cc0", "public domain", "pd", "cc by", "cc-by"))


def _commons_credit(page: dict, title: str, lic: str) -> str:
    return f"Wikimedia Commons — {title} ({lic})"


def _load_mismatch_skip() -> set[str]:
    """Load titles of previously mismatched images (expired entries removed)."""
    skip_file = ASSET_ROOT.parent / "a1_mismatch_skip.json"
    if not skip_file.exists():
        return set()
    
    try:
        with open(skip_file, encoding="utf-8") as f:
            data = json.load(f)
        today = datetime.now().date().isoformat()
        expired = [k for k, v in data.items() if v < today]
        if expired:
            data = {k: v for k, v in data.items() if k not in expired}
            with open(skip_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        return set(data.keys())
    except Exception:
        return set()

def _add_mismatch_skip(title: str) -> None:
    """Add a title to mismatch skip list (expires in 7 days)."""
    skip_file = ASSET_ROOT.parent / "a1_mismatch_skip.json"
    data = {}
    if skip_file.exists():
        try:
            with open(skip_file, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            pass
    
    expire_date = (datetime.now() + timedelta(days=7)).date().isoformat()
    data[title] = expire_date
    
    try:
        with open(skip_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception:
        pass

def _vision_verify(scene: dict, path: Path, topic: str = "") -> bool | None:
    """Verify image matches scene using Gemini vision API."""
    key = os.environ.get("GEMINI_API_KEY_MARK") or os.environ.get("GEMINI_API_KEY")
    if not key or not path.exists():
        return None
    
    try:
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")
        
        prompt = ("You check whether a stock photo fits one YouTube Shorts scene.\n"
                 f"Scene script: {scene.get('text', '')} {scene.get('tts', '')}\n"
                 f"Expected image: {scene.get('image_prompt', '') or topic}\n"
                 "Does this image actually show the scene? Reply only YES or NO.")
        
        models = ["gemini-3.5-flash-lite", "gemini-3-flash-preview"]
        for model in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
            payload = {
                "contents": [{
                    "parts": [
                        {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
                        {"text": prompt}
                    ]
                }],
                "generationConfig": {"temperature": 0}
            }
            
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    result = json.loads(resp.read().decode("utf-8"))
                    text = result.get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "").strip().upper()
                    if "YES" in text:
                        return True
                    if "NO" in text:
                        return False
            except urllib.error.HTTPError as e:
                if e.code in (429, 404, 400):  # 한도·모델 없음·잘못된 요청 → 다음 모델로
                    time.sleep(1)
                    continue
                return None
            except Exception:
                return None
        
        return None
    except Exception:
        return None

def _from_commons(queries: list[str], out: Path, skip: set | None = None, scene: dict | None = None, topic: str = "",
                  allow_svg: bool = False, reuse_ok: bool = False, zoom_mode: str = "",
                  alt: bool = False) -> dict | None:
    """Wikimedia Commons 실사 — 사진(jpg/png) + CC0/PD/CC BY/BY-SA. 쿼리 후보를 차례로 시도(이미 쓴 사진은 건너뜀).

    allow_svg: .svg 후보 허용(iiurlwidth=1080 PNG 썸네일, 크기 판정은 thumbwidth/thumbheight).
    reuse_ok: used_titles 재사용 허용(reuse_zoom_ok 채널) — zoom_mode 로 크롭 변형을 다르게 준다.
    """
    skip = skip or set()
    mismatch_skip = _load_mismatch_skip()
    
    for query in queries:
        if not query.strip():
            continue
        toks = [t for t in __import__("re").findall(r"[a-z]{3,}", query.lower())]
        params = {
            "action": "query", "generator": "search", "gsrsearch": query, "gsrnamespace": "6",
            "gsrlimit": ("24" if alt else "12"), "prop": "imageinfo", "iiprop": "url|size|extmetadata",
            "iiurlwidth": _commons_iiurlwidth(allow_svg), "format": "json",
        }
        url = COMMONS_API + "?" + urllib.parse.urlencode(params)
        try:
            req = urllib.request.Request(url, headers={**UA, "User-Agent": "lab-studio/1.0 (contact: fishboy917@gmail.com)"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            continue
        
        pages = ((data.get("query") or {}).get("pages") or {}).values()
        for page in pages:
            title = str(page.get("title") or "")
            if not _title_allowed(title, allow_svg):
                continue
            skip_it, reused = _skip_decision(title, skip, mismatch_skip, reuse_ok)
            if skip_it:
                continue
                
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}
            lic = str((meta.get("LicenseShortName") or {}).get("value") or "").strip()
            if not _license_ok(lic):
                continue
                
            if not _size_ok(info, title, allow_svg):
                continue
                
            thumb = str(info.get("thumburl") or "")
            if not thumb:
                continue
                
            # Get description from metadata
            desc = str((meta.get("ImageDescription") or {}).get("value") or "")
            desc = __import__("re").sub(r"<[^>]+>", "", desc)  # Remove HTML tags
            
            # 1st stage filter: description contains query tokens or is empty
            if toks and desc:
                desc_toks = set(__import__("re").findall(r"[a-z]{3,}", desc.lower()))
                if not any(t in desc_toks for t in toks):
                    continue
                    
            try:
                req = urllib.request.Request(thumb, headers={**UA, "User-Agent": "lab-studio/1.0 (contact: fishboy917@gmail.com)"})
                with urllib.request.urlopen(req, timeout=45) as resp:
                    raw = resp.read()
                    
                im = _crop_variant(Image.open(io.BytesIO(raw)), zoom_mode if reused else "")
                tmp = out.with_suffix(".tmp.jpg")
                im.save(tmp, "JPEG", quality=88, optimize=True)
                
                verdict = None
                if _valid_image(tmp):
                    # 2nd stage: vision verification if scene provided
                    verdict = _vision_verify(scene, tmp, topic) if scene else None
                    if scene and verdict is True:
                        os.replace(tmp, out)
                        return {
                            "source": "wikimedia",
                            "credit": _commons_credit(page, title, lic)[:200],
                            "desc": desc[:120],
                            "match": "verified",
                            "reused": reused,
                            "zoom": (zoom_mode if reused else "")
                        }
                    elif not scene:  # No scene = skip verification
                        os.replace(tmp, out)
                        return {
                            "source": "wikimedia", 
                            "credit": _commons_credit(page, title, lic)[:200],
                            "desc": desc[:120],
                            "match": "",
                            "reused": reused,
                            "zoom": (zoom_mode if reused else "")
                        }
                        
                tmp.unlink(missing_ok=True)
                if scene and verdict is False:  # Only clear mismatches (None = API 오류는 mismatch 로 등록하지 않는다)
                    _add_mismatch_skip(title)
            except Exception:  # noqa: BLE001
                continue
                
    return None


def build_queries(scene: dict, conf: dict, topic: str, index: int = 0, alt: bool = False) -> list[str]:
    """Wikimedia 검색 쿼리 후보(앞이 장면 맞춤, 뒤가 채널 기본 — 장면마다 순서를 돌려 같은 사진이 반복되지 않게).

    alt=True(자동 재시도 '다른 방법' 강제)이면 검색어 변형을 추가하고 채널 기본 쿼리 회전을 한 칸 밀어 후보를 바꾼다.
    """
    out: list[str] = []
    iq = str(scene.get("image_query") or "").strip()
    if iq:
        out.append(iq)
    if alt and iq:
        out.append(iq + " diagram")
        out.append(iq + " explained")
    policy = (conf or {}).get("image_policy") or IMAGE_POLICY.get((conf or {}).get("key") or "", {})
    if policy.get("reuse_zoom_ok") and index > 0 and iq:
        out.append(iq + (" close up detail" if index % 3 == 1 else " comparison view"))
    
    # Extract keywords from image_prompt (remove stopwords)
    stopwords = {"a","an","the","of","in","on","with","and","or","to","for","is","are","that","this","view","shot","photo","image","picture"}
    prompt = str(scene.get("image_prompt") or "")
    prompt_keywords = [w for w in prompt.split() if len(w) >= 3 and w.lower() not in stopwords]
    if prompt_keywords:
        out.append(" ".join(prompt_keywords[:4]))
    
    text = " ".join(str(x or "") for x in (topic, scene.get("text"), scene.get("tts")))
    hits: list[str] = []
    for ko, en in KO_EN:
        if ko.lower() in text.lower() and en not in hits:
            hits.append(en)
    if hits:
        out.append(" ".join(hits[:3]))
    
    base_q = CHANNEL_QUERIES.get(conf.get("key") or "", [])
    if base_q:
        k = (index + (1 if alt else 0)) % len(base_q)
        out.extend(base_q[k:] + base_q[:k])
    
    seen: set[str] = set()
    uniq = []
    for q in out:
        if q and q not in seen:
            seen.add(q)
            uniq.append(q)
    return uniq


def _from_pool(channel_key: str, index: int, out: Path) -> dict | None:
    folder = POOL_DIR / (channel_key or "")
    try:
        files = sorted(p for p in folder.glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    except OSError:
        files = []
    if not files:
        return None
    src = files[index % len(files)]
    try:
        im = _to_vertical(Image.open(src))
        im.save(out, "JPEG", quality=88, optimize=True)
        if _valid_image(out):
            return {"source": "pool", "credit": src.name}
    except Exception:  # noqa: BLE001
        pass
    return None


def _dhash(path_or_img, size: int = 8) -> str:
    """8×8 지각 해시(차분 해시) — 같은/비슷한 그림 판별."""
    try:
        im = path_or_img if hasattr(path_or_img, "convert") else Image.open(path_or_img)
        g = im.convert("L").resize((size + 1, size), Image.LANCZOS)
        px = list(g.getdata())
        bits = []
        for r in range(size):
            row = px[r * (size + 1):(r + 1) * (size + 1)]
            for c in range(size):
                bits.append("1" if row[c] > row[c + 1] else "0")
        return hex(int("".join(bits), 2))[2:].zfill(16)
    except Exception:  # noqa: BLE001
        return ""


def _hamming(a: str, b: str) -> int:
    if not a or not b:
        return 99
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def check_scene_duplicates(images: list[dict], reuse_zoom_ok: bool = False, threshold: int = 6) -> list[dict]:
    """장면 이미지 중복 목록 — 해시 거리 < threshold 면 중복(1개라도 있으면 렌더 차단).
    reuse_zoom_ok=True 채널은 실제 크롭 결과 해시가 다르면(거리 ≥ threshold) 통과."""
    dups: list[dict] = []
    seen: list[tuple[int, str]] = []
    for i, rec in enumerate(images or []):
        path = str((rec or {}).get("path") or "")
        if not path or not Path(path).exists():
            continue
        if str((rec or {}).get("source") or "") == "chart":
            continue   # 2026-12-20: 눈깜빡 차트 3컷은 같은 도표의 전체 컷(확대 금지) — 중복 검사 제외(증거 sha256·scale로 구분)
        h = _dhash(path)
        for prev_i, prev_h in seen:
            if h and prev_h and _hamming(h, prev_h) < threshold:
                dups.append({"scene": i + 1, "same_as": prev_i + 1, "reason": "near_duplicate"})
                break
        seen.append((i, h))
    return dups


def verify_scene_images(script: dict, images: list[dict], conf: dict | None = None, 
                       video_id: str = "", log_fn=None) -> list[dict]:
    """Verify existing scene images match their scenes using vision API."""
    if not images or not script.get("scenes"):
        return images
        
    scenes = script["scenes"]
    topic = str(script.get("title") or "")
    
    for rec in images:
        if rec.get("custom"):          # 대표님 제공/편집 실사 컷(custom_sources) — 자동 verified 부여 제거
            if not rec.get("path") or not Path(str(rec.get("path"))).exists():
                rec["match"] = "none"
            elif str(rec.get("match") or "") not in ("verified", "custom_ok"):
                rec["match"] = "custom_ok"
            continue
        if str(rec.get("source") or "") == "chart" and str(rec.get("match") or "") == "verified":
            continue
        if rec.get("pool_verified") and str(rec.get("match") or "") == "verified":
            continue   # 자동 승인 사진 풀(N12 Vision 4문항 통과분) — 적재 시 이미 검수 통과
        if not rec.get("path"):
            rec["match"] = "none"
            continue
            
        path = Path(rec["path"])
        if not path.exists():
            rec["match"] = "none"
            continue
            
        scene = scenes[rec["scene"] - 1]
        verified = _vision_verify(scene, path, topic)
        rec["match"] = "verified" if verified is True else ("mismatch" if verified is False else "error")
        rec["vision_error"] = (verified is None)
        
        if log_fn:
            _log(log_fn, "INFO" if verified is True else "WARN", 
                f"Vision 검증 {video_id[:8]} #{rec['scene']} → {'일치' if verified is True else ('불일치' if verified is False else '오류')}")
    
    # Update manifest if video_id provided
    if video_id:
        outdir = ASSET_ROOT / str(video_id)
        if image_reuse_key() == "topic":
            # 2027-01-02 P4 — 주제 재사용 모드: 검증 결과를 주제 폴더 manifest 에 남긴다(검증 통과분만 다음에 재사용)
            _p0 = next((str((r or {}).get("path") or "") for r in (images or []) if str((r or {}).get("path") or "")), "")
            if _p0:
                outdir = Path(_p0).parent
        manifest_path = outdir / "images.json"
        try:
            manifest_path.write_text(
                json.dumps(images, ensure_ascii=False, indent=1), 
                encoding="utf-8"
            )
        except Exception:
            pass
            
    return images

# ============================================================ 2026-12-25 SHP — 렌더 전 상품 옵션 일관성 사전 검수
OPTION_CHECK_CHANNELS = ("comma", "commafinds")


def option_consistency_paths(images: list) -> list:
    """검수할 상품 사진 경로 목록 [(scene, path)] — custom(대표 제공·캐비넷 실물 컷) 또는 source='product' 만, 장면 순서대로."""
    out = []
    for rec in (images or []):
        if not isinstance(rec, dict):
            continue
        path = str(rec.get("path") or "").strip()
        if not path:
            continue
        src = str(rec.get("source") or "").strip().lower()
        if rec.get("custom") or src == "product":
            out.append((int(rec.get("scene") or (len(out) + 1)), path))
    return out


def _option_vision_check(paths: list, title: str, key: str) -> dict | None:
    """Gemini 비전 1회 호출 — 사진 전부가 같은 옵션(색상·용량·사이즈·모델·브랜드)인지. 못 하면 None(통과 위임)."""
    parts = []
    for i, (_scene, p) in enumerate(paths, 1):
        try:
            with open(p, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("utf-8")
        except OSError:
            continue
        parts.append({"text": f"사진 {i}:"})
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})
    if len(parts) < 2:
        return None
    prompt = (
        "You are checking whether the product photos of one YouTube Shorts video all show the SAME product option.\n"
        f"Product title (cabinet): {title}\n"
        "All photos must show the same color, capacity/size (e.g. 36L vs 72L, 5000mAh vs 10000mAh), model and brand.\n"
        "If any photo shows a different color, a different capacity/size, a different option (e.g. 'Dual Slots' 2-slot vs 3-slot), "
        "or another brand/model, consistent=false.\n"
        'Reply only JSON: {"consistent": true|false, "reason": "short reason (Korean ok)"}'
    )
    parts.append({"text": prompt})
    for model in ("gemini-3.5-flash-lite", "gemini-3-flash-preview"):
        try:
            payload = {"contents": [{"role": "user", "parts": parts}],
                       "generationConfig": {"temperature": 0, "maxOutputTokens": 512}}
            req = urllib.request.Request(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            text = "".join(p.get("text", "") for p in result.get("candidates", [{}])[0].get("content", {}).get("parts", []))
            m = re.search(r"\{.*\}", text, re.S)
            data = json.loads(m.group(0)) if m else None
            if isinstance(data, dict) and "consistent" in data:
                return {"consistent": bool(data.get("consistent")), "reason": str(data.get("reason") or "")[:240], "model": model}
        except urllib.error.HTTPError as e:
            if e.code in (429, 404, 400):   # 한도·모델 없음·잘못된 요청 → 다음 모델로
                time.sleep(1)
                continue
            return None
        except Exception:  # noqa: BLE001
            return None
    return None


def check_option_consistency(script: dict, images: list, conf: dict | None = None, video_id: str = "", log_fn=None) -> dict:
    """렌더 전 상품 사진 옵션·색상·용량 일관성 사전 검수 — 쇼핑 2채널(comma·commafinds) 상품 사진 2장 이상만.
    반환 {"checked": bool, "ok": bool, "reason": str, "model": str}.
    키 없음·호출 실패는 통과 위임(fail-open) — 마크 QM ⑳·⑱~⑳ 백스톱이 후속 안전망이다."""
    ch = str((conf or {}).get("key") or "").strip()
    if ch not in OPTION_CHECK_CHANNELS:
        return {"checked": False, "ok": True}
    recs = option_consistency_paths(images)
    if len(recs) < 2:
        return {"checked": False, "ok": True}
    key = os.environ.get("GEMINI_API_KEY_MARK") or os.environ.get("GEMINI_API_KEY")
    if not key:
        return {"checked": False, "ok": True}
    seen = []
    for _scene, p in recs:
        if p not in seen:
            seen.append(p)
    # 2026-12-25 SHP — _option_vision_check 는 [(장면, 경로)] 쌍을 받는다. 경로 문자열만 넘기면
    #   for i, (_scene, p) 풀기에서 ValueError(too many values to unpack) → 검사가 매번 조용히 건너뛰어졌다(7cf5992e 실측).
    res = _option_vision_check([(i, p) for i, p in enumerate(seen[:4], 1)], str((script or {}).get("title") or ""), key)
    if res is None:
        return {"checked": False, "ok": True}
    if log_fn:
        _log(log_fn, "INFO" if res["consistent"] else "WARN",
             f"옵션 일관성 사전검수 {video_id[:8]} → {'일치' if res['consistent'] else '혼입: ' + res['reason'][:80]}")
    return {"checked": True, "ok": res["consistent"],
            "reason": "" if res["consistent"] else (res["reason"] or "서로 다른 옵션 사진"),
            "model": res.get("model") or ""}


# ============================================================ 비쇼핑 뉴스 2채널(등대·벡터) 장면 이미지 (2026-12-24 N8a)
NEWS_POOL_CREDIT_PREFIX = "AI 생성 이미지(가상 인물) · "


def _pool_apply(channel: str, wanted_tag: str, out: Path, used_tags: set, log_fn=None, force: bool = False) -> dict | None:
    """자동 승인 사진 풀에서 1장 — pool_tag(또는 LRU 회전) → out 으로 저장. 없으면 인라인 보충 1회. 실패 None.
    2026-12-24 A안: NEWS_VISUAL_MODE=card_only(기본)면 인물 사진 풀을 쓰지 않는다(즉시 None).
    2027-01-02 LH v4: force=True 는 등대 v4 파일럿(LH_NEWS_FORMAT=v4)에서만 — card_only 여도 사진 풀을 쓴다."""
    if news_visual_mode() != "photo_mixed" and not force:
        return None
    try:
        from mw_photo_pool import pick as _ppick, mark_used as _pused, ensure_one as _pensure
    except Exception as err:  # noqa: BLE001
        _log(log_fn, "WARN", f"A1 사진 풀 모듈 불러오기 실패: {str(err)[:120]}")
        return None
    item = None
    try:
        item = _ppick(channel, wanted_tag=wanted_tag, taken=used_tags)
        if item is None and not wanted_tag:
            item = _pensure(channel, log_fn=log_fn)   # 인라인 보충 1회(생성 → 크롭·1080×1920 업스케일 → Vision → 풀 저장)
            if item is not None:
                item = _ppick(channel, wanted_tag=str(item.get("tag") or ""), taken=used_tags) or item
    except Exception as err:  # noqa: BLE001
        _log(log_fn, "WARN", f"A1 사진 풀 처리 실패: {str(err)[:140]}")
        item = None
    if not item:
        return None
    src = Path(str(item.get("path") or ""))
    if not src.is_file():
        return None
    try:
        im = Image.open(src).convert("RGB")
        if im.size != (W, H):
            im = _to_vertical(im, "pad")
        im.save(out, "JPEG", quality=92, optimize=True)
    except Exception:  # noqa: BLE001
        try:
            out.write_bytes(src.read_bytes())
        except Exception:  # noqa: BLE001
            return None
    if not _valid_image(out):
        return None
    tag = str(item.get("tag") or "")
    if tag:
        used_tags.add(tag)
    try:
        _pused(channel, tag)
    except Exception:  # noqa: BLE001
        pass
    return {"path": str(out), "source": "pool", "match": "verified", "pool_verified": True,
            "pool_tag": tag, "credit": str(item.get("credit") or (NEWS_POOL_CREDIT_PREFIX + tag))}


def _official_image_download(img_url: str, out: Path, timeout: int = 20) -> bool:
    """공식 이미지 직접 주소 → out 저장(성공 시 True)."""
    img_url = str(img_url or "").strip()
    if not img_url.startswith("http"):
        return False
    try:
        req = urllib.request.Request(img_url, headers=UA)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
        if len(raw) < 2000:
            return False
        tmp = out.with_suffix(".raw")
        tmp.write_bytes(raw)
        im = Image.open(tmp).convert("RGB")
        im = _to_vertical(im, "pad")
        im.save(out, "JPEG", quality=92, optimize=True)
        try:
            tmp.unlink()
        except OSError:
            pass
        return _valid_image(out)
    except Exception:  # noqa: BLE001
        return False


def _news_card_image(script, conf, sc, out: Path, src_name: str, src_date: str, card_facts, index: int, total: int,
                     log_fn=None) -> dict:
    """등대 카드 장면 — card_facts 만 넘겨 generate_news_infographic 로 자체 요약 카드(Pillow)."""
    try:
        import mw_pillow_chart as _pc
        facts = [str(x).strip() for x in (card_facts or []) if str(x).strip()][:3]
        if not facts:
            facts = [str(sc.get("text") or sc.get("tts") or "")[:28]]
        ev = _pc.generate_news_infographic(str(script.get("title") or ""), facts, src_name, src_date, out,
                                           index=index, total=total,
                                           channel=str((conf or {}).get("key") or "lighthouse"))
        ok = out.exists() and out.stat().st_size >= 4000
        return {"path": str(out) if ok else "", "source": "chart", "match": "verified" if ok else "mismatch",
                "credit": ("자체 카드 — 출처 " + " · ".join(x for x in (src_name, src_date) if x)).strip(),
                "chart": {k: ev.get(k) for k in ("type", "parameters", "answer", "prompt_hint", "template_version", "seed", "sha256", "motion")},
                "card_facts": facts}
    except Exception as err:  # noqa: BLE001
        _log(log_fn, "WARN", f"A1 뉴스 카드 생성 실패: {str(err)[:140]}")
        return {"path": "", "source": "chart", "match": "mismatch"}

def _news_scene_card_facts(sc, card_facts, i: int, used: set | None = None) -> list[str]:
    """card_only 카드 불릿 — ① 그 장면 대본 text 줄(≤2) ② card_facts[장면 번호] 1줄(+남은 자리 보충)
    2026-12-24 N3 — 카드 간 교차 중복 0: used(앞 카드에서 이미 쓴 불릿)에 있는 줄은 건너뛴다."""
    used = used if isinstance(used, set) else set()
    norm = lambda x: " ".join(str(x or "").split())
    facts: list[str] = []
    for ln in [ln.strip() for ln in str((sc or {}).get("text") or "").split("\n") if ln.strip()][:2]:
        if norm(ln) in used or ln in facts:
            continue
        facts.append(ln)
        used.add(norm(ln))
    cf = [str(x).strip() for x in (card_facts or []) if str(x).strip()]
    if cf:
        k = i % len(cf)          # card_facts = 장면 수면 그 장면 몫(i) · 아니면 순환
        for f in cf[k:] + cf[:k]:
            if len(facts) >= 3:
                break
            if f in facts or norm(f) in used:
                continue
            facts.append(f)
            used.add(norm(f))
    if not facts:
        facts = [str((sc or {}).get("text") or (sc or {}).get("tts") or "")[:28]]
    return [f[:56] for f in facts[:3]]


# 2027-01-02 LH v4 — 등대지기 새 포맷(파일럿 · LH_NEWS_FORMAT=v4 에서만) · 인물 컷 Pollinations 편당 최대 2장
LH_V4_POLLINATIONS_MAX = 2


def _lh_v4_official_box(out: Path, src_name: str, src_date: str) -> bool:
    """v4 1컷 공고문 실물 — 빨간 강조 박스 오버레이 + 화면 아래 출처·날짜 표기(개인정보 가림은 공급 측 책임)."""
    if Image is None:
        return False
    try:
        from PIL import ImageDraw, ImageFont
        im = Image.open(out).convert("RGB")
        w, h = im.size
        d = ImageDraw.Draw(im, "RGBA")
        bw = max(10, int(w * 0.016))
        d.rectangle([int(w * 0.06), int(h * 0.16), int(w * 0.94), int(h * 0.62)],
                    outline=(220, 30, 30, 255), width=bw)
        band_h = max(56, int(h * 0.055))
        y0 = int(h * 0.92) - band_h
        d.rectangle([0, y0, w, y0 + band_h], fill=(0, 0, 0, 140))
        label = ("출처: " + (src_name or "").strip() + " · " + (src_date or "").strip()).strip(" ·")
        font = None
        for fp in (str(Path(__file__).resolve().parent.parent / "assets" / "fonts" / "Pretendard-Bold.otf"),
                   r"C:\Windows\Fonts\Pretendard-Bold.otf", r"C:\Windows\Fonts\malgunbd.ttf"):
            if Path(fp).is_file():
                try:
                    font = ImageFont.truetype(fp, int(band_h * 0.46))
                    break
                except Exception:  # noqa: BLE001
                    continue
        if font is None:
            font = ImageFont.load_default()
        tw = d.textlength(label, font=font)
        d.text(((w - tw) / 2, y0 + band_h * 0.22), label, font=font, fill=(255, 255, 255, 255))
        im.save(out, "JPEG", quality=92, optimize=True)
        return True
    except Exception:  # noqa: BLE001
        return False


def _ensure_lh_v4_images(script: dict, conf: dict, video_id: str, topic: str, outdir: Path,
                         manifest_path: Path, log_fn=None) -> list[dict]:
    """2027-01-02 LH v4 — 등대지기 새 포맷(파일럿 · LH_NEWS_FORMAT=v4 에서만).

    1컷: 공고문·보도자료 실물 1장 + 빨간 강조 박스 + 출처·날짜 표기(공고 편 · 실물 없으면 1컷도 인물).
    2~4컷: 풀화면 인물 표정·생활 변화 — 자동 승인 사진 풀 우선 · Pollinations 편당 최대 2장.
    카드(generate_news_infographic)로 몰래 대체하지 않는다 — 이미지가 없으면 match 를 비워 호출부가 보류하게 둔다.
    """
    shots = script.get("scene_shots") or []
    scenes = script.get("scenes") or []
    news_src = script.get("news_source") if isinstance(script.get("news_source"), dict) else {}
    src_name = str(news_src.get("name") or "")
    src_date = str(news_src.get("date") or "")
    outdir.mkdir(parents=True, exist_ok=True)
    results, used_tags = [], set()
    pol_state = {"n": 0}
    sh0 = shots[0] if shots and isinstance(shots[0], dict) else {}
    official_url = str(sh0.get("image_url") or "").strip()
    if not official_url and str((sh0 or {}).get("shot") or "") == "official":
        official_url = str(news_src.get("official_image_url") or "").strip()
    for i, sc in enumerate(scenes):
        out = outdir / f"scene_{i + 1:02d}.jpg"
        rec = {"scene": i + 1, "path": "", "source": "", "prompt": build_prompt(sc, conf, str(topic or ""), i)[:240],
               "credit": "", "match": "", "shot": ""}
        if i == 0 and official_url:
            if _official_image_download(official_url, out):
                _lh_v4_official_box(out, src_name, src_date)
                rec.update({"path": str(out), "source": "official", "match": "verified", "shot": "official",
                            "credit": str(sh0.get("image_credit") or "") or ("공식 이미지 — " + src_name)})
                _log(log_fn, "INFO", f"A1 LH v4 1컷 공고문 실물 + 빨간 박스 {video_id[:8]}")
            else:
                _log(log_fn, "WARN", f"A1 LH v4 공고문 실물 내려받기 실패 {video_id[:8]} — 1컷도 인물로")
            if rec["path"]:
                results.append(rec)
                continue
        rec["shot"] = "person"
        got = _pool_apply("lighthouse", "", out, used_tags, log_fn, force=True)
        if got:
            rec.update(got)
            _log(log_fn, "INFO", f"A1 LH v4 인물 컷 {video_id[:8]} #{i + 1} ← pool {got.get('pool_tag')}")
        else:
            ok = False
            if pol_state["n"] < LH_V4_POLLINATIONS_MAX:
                seed = int(hashlib.sha1(f"{video_id}-{i}".encode("utf-8")).hexdigest()[:8], 16) % 1_000_000
                ok = _from_pollinations(build_prompt(sc, conf, str(topic or ""), i), seed, out)
                if ok:
                    pol_state["n"] += 1
                    rec.update({"path": str(out), "source": "pollinations", "match": ""})
                    _log(log_fn, "INFO", f"A1 LH v4 인물 컷 {video_id[:8]} #{i + 1} ← pollinations ({pol_state['n']}/{LH_V4_POLLINATIONS_MAX})")
            if not ok:
                rec.update({"source": "pool", "match": "pool_empty"})
                _log(log_fn, "WARN", f"A1 LH v4 파일럿 보류 {video_id[:8]} #{i + 1} — 인물 이미지 없음(사진 풀 0 · Pollinations 한도 {LH_V4_POLLINATIONS_MAX}장) · 카드 대체 안 함")
        results.append(rec)
    try:
        manifest_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return results


def _ensure_news_scene_images(script: dict, conf: dict, video_id: str, topic: str, outdir: Path,
                              manifest_path: Path, log_fn=None) -> list[dict]:
    """뉴스 2채널 장면 이미지 — scene_shots[].shot 별 분기(등대 ①person→②card/official→③person→④person · 벡터 첫 컷 person).
    card → card_facts 만의 자체 요약 카드 / person → 자동 승인 사진 풀 우선(서버 pool_tag 배정·reuse_of 재사용·LRU 회전)
    → 없으면 인라인 보충 1회 → 실패면 match="pool_empty"(호출부가 그 회차를 skipped 로 마감).
    official → 인계 official_image_url 있을 때만 내려받고 실패하면 card 로 대체.
    2026-12-24 A안: NEWS_VISUAL_MODE=card_only(기본)면 person 장면도 자체 뉴스 카드로 생성(인물 사진 없음 ·
    카드 불릿 = _news_scene_card_facts, index/total = 장면 번호/전체 장면 수). official(공식 이미지 URL)만 그대로 내려받는다.
    """
    channel = str((conf or {}).get("key") or "")
    card_only = news_visual_mode() == "card_only"
    if channel == "lighthouse" and lh_news_format() == "v4":
        # 2027-01-02 LH v4 — 등대지기 새 포맷 파일럿: 카드(generate_news_infographic) 미호출
        return _ensure_lh_v4_images(script, conf, video_id, topic, outdir, manifest_path, log_fn)
    shots = script.get("scene_shots") or []
    scenes = script.get("scenes") or []
    news_src = script.get("news_source") if isinstance(script.get("news_source"), dict) else {}
    src_name = str(news_src.get("name") or "")
    src_date = str(news_src.get("date") or "")
    card_facts = [str(x).strip() for x in (script.get("card_facts") or []) if str(x).strip()]
    card_pos = [i for i, sh in enumerate(shots) if str((sh or {}).get("shot") or "") == "card"]
    total_scenes = max(1, len(scenes))
    outdir.mkdir(parents=True, exist_ok=True)
    results, assigned, used_tags = [], {}, set()
    _used_bullets: set = set()      # 2026-12-24 N3 — 카드 간 교차 중복 0(앞 카드 불릿 기억)
    for i, sc in enumerate(scenes):
        sh = shots[i] if i < len(shots) and isinstance(shots[i], dict) else {}
        shot = str(sh.get("shot") or "person")
        out = outdir / f"scene_{i + 1:02d}.jpg"
        rec = {"scene": i + 1, "path": "", "source": "", "prompt": build_prompt(sc, conf, str(topic or ""), i)[:240],
               "credit": "", "match": "", "shot": shot}
        if card_only:
            # 2026-12-24 A안 — 전 장면 뉴스 카드·인포그래픽(인물 실사 없음). official(공식 이미지 URL)만 예외
            if shot == "official" and str(sh.get("image_url") or "").strip():
                if _official_image_download(str(sh.get("image_url") or ""), out):
                    rec.update({"path": str(out), "source": "official", "match": "verified",
                                "credit": str(sh.get("image_credit") or "") or ("공식 이미지 — " + src_name)})
                    results.append(rec)
                    continue
            rec.update(_news_card_image(script, conf, sc, out, src_name, src_date,
                                        _news_scene_card_facts(sc, card_facts, i, _used_bullets), i + 1, total_scenes, log_fn))
            results.append(rec)
            _log(log_fn, "INFO", f"A1 뉴스 카드 이미지 {video_id[:8]} #{i + 1} ← news_infographic(card_only {i + 1}/{total_scenes})")
            continue
        if shot == "card" or (shot == "official" and not str(sh.get("image_url") or "").strip()):
            idx = (card_pos.index(i) + 1) if i in card_pos else 1
            rec.update(_news_card_image(script, conf, sc, out, src_name, src_date, card_facts, idx,
                                        max(1, len(card_pos)), log_fn))
            results.append(rec)
            continue
        if shot == "official":
            if _official_image_download(str(sh.get("image_url") or ""), out):
                rec.update({"path": str(out), "source": "official", "match": "verified",
                            "credit": str(sh.get("image_credit") or "") or ("공식 이미지 — " + src_name)})
            else:
                rec.update(_news_card_image(script, conf, sc, out, src_name, src_date, card_facts, 1,
                                            max(1, len(card_pos) or 1), log_fn))
            results.append(rec)
            continue
        # person — 자동 승인 사진 풀 우선 · reuse_of 는 앞 person 장면의 pool_tag 재사용
        reuse_of = int(sh.get("reuse_of") or 0)
        tag = assigned.get(reuse_of) if reuse_of else str(sh.get("pool_tag") or "")
        got = _pool_apply(channel, tag, out, used_tags, log_fn)
        if got is None and not tag:
            got = _pool_apply(channel, "", out, used_tags, log_fn)
        if got:
            rec.update(got)
            rec["reuse_of"] = reuse_of
            if not reuse_of and got.get("pool_tag"):
                assigned[i + 1] = got["pool_tag"]
            _log(log_fn, "INFO", f"A1 뉴스 장면 이미지 {video_id[:8]} #{i + 1} ← pool {got.get('pool_tag')} (reuse_of {reuse_of})")
        else:
            rec.update({"source": "pool", "match": "pool_empty"})
            _log(log_fn, "WARN", f"A1 뉴스 인물 이미지 없음 {video_id[:8]} #{i + 1} — pool_empty(그 회차 skipped)")
        results.append(rec)
    try:
        manifest_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return results


_CARD3_BACKDROP_TIMEOUT = 6.0       # 배경 조회 호출 1회 타임아웃(초)
_CARD3_BACKDROP_DEADLINE_SEC = 8.0  # 배경 조회 전체 상한(초) — 검색·내려받기 합계가 넘으면 그라데이션 폴백(렌더 앞 대기 상한)


def card3_backdrop(title: str, video_id: str, log_fn=None) -> str:
    """주제별 무료 배경 사진 슬롯(2026-12-25 C3M) — .env 의 PEXELS_API_KEY → PIXABAY_API_KEY 순으로 1장 받아 저장.
    키가 없거나 검색·내려받기 실패(타임아웃 포함)면 조용히 "" — 조립기가 채널 그라데이션 배경으로 폴백한다(에러 없음).
    v1.1: 조회 전체에 8초 상한(_CARD3_BACKDROP_DEADLINE_SEC) · 캐시 파일명에 검색어 해시(제목이 바뀌는 수정 요청에서 옛 사진 재사용 방지)
    · 어느 사진인지 추적용 backdrop_meta.json(제공처·검색어·작가·원본 페이지)."""
    try:
        outdir = ASSET_ROOT / str(video_id)
        outdir.mkdir(parents=True, exist_ok=True)
        qs = _card3_backdrop_queries(title)      # 한글 제목 → 영문 낱말(KO_EN) 순으로 시도 — 한글 검색 결과가 없으면 영문으로 한 번 더
        if not qs:
            return ""
        out = outdir / ("backdrop_" + hashlib.md5(qs[0].encode("utf-8")).hexdigest()[:8] + ".jpg")
        if _valid_image(out):
            return str(out)
        deadline = time.time() + float(_CARD3_BACKDROP_DEADLINE_SEC)

        def _left() -> float:
            return min(float(_CARD3_BACKDROP_TIMEOUT), deadline - time.time())

        url, src, q, credit = "", "", qs[0], ""
        pk = (os.environ.get("PEXELS_API_KEY") or "").strip()
        bk = (os.environ.get("PIXABAY_API_KEY") or "").strip()
        if pk:
            for _q in qs:
                if _left() < 0.5:
                    break
                try:
                    raw = _card3_backdrop_fetch(
                        "https://api.pexels.com/v1/search?query=" + urllib.parse.quote(_q) + "&per_page=1&orientation=portrait",
                        {"Authorization": pk}, timeout=_left())
                    photos = (json.loads(raw.decode("utf-8")) or {}).get("photos") or []
                except Exception as err:  # noqa: BLE001
                    _log(log_fn, "WARN", f"A1 카드 모션 Pexels 실패(그라데이션 폴백): {type(err).__name__}: {str(err)[:100]}")
                    break
                if photos:
                    ph = photos[0] or {}
                    s_ = ph.get("src") or {}
                    url, src, q = str(s_.get("portrait") or s_.get("large") or s_.get("large2x") or ""), "Pexels", _q
                    credit = " · ".join(str(x) for x in (ph.get("photographer"), ph.get("url")) if x)
                    break
        if not url and bk:
            for _q in qs:
                if _left() < 0.5:
                    break
                try:
                    raw = _card3_backdrop_fetch(
                        "https://pixabay.com/api/?key=" + urllib.parse.quote(bk) + "&q=" + urllib.parse.quote(_q)
                        + "&image_type=photo&orientation=vertical&safesearch=true&per_page=3", {}, timeout=_left())
                    hits = (json.loads(raw.decode("utf-8")) or {}).get("hits") or []
                except Exception as err:  # noqa: BLE001
                    _log(log_fn, "WARN", f"A1 카드 모션 Pixabay 실패(그라데이션 폴백): {type(err).__name__}: {str(err)[:100]}")
                    break
                if hits:
                    h_ = hits[0] or {}
                    url, src, q = str(h_.get("largeImageURL") or ""), "Pixabay", _q
                    credit = " · ".join(str(x) for x in (h_.get("user"), h_.get("pageURL")) if x)
                    break
        if not url.startswith("http") or _left() < 0.5:
            return ""
        data = _card3_backdrop_fetch(url, {}, timeout=_left())
        if len(data) < 8000:
            return ""
        tmp = outdir / "backdrop_dl.jpg"
        tmp.write_bytes(data)
        try:
            with Image.open(tmp) as im:
                im = im.convert("RGB")
                if im.size[0] < 480 or im.size[1] < 640:
                    return ""
                im.save(out, "JPEG", quality=92)
        finally:
            tmp.unlink(missing_ok=True)
        if _valid_image(out):
            try:      # 사진 추적(라이선스 표기 의무는 없지만 어느 사진인지 남긴다)
                (outdir / "backdrop_meta.json").write_text(json.dumps(
                    {"provider": src, "query": q, "credit": credit, "file": out.name}, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
            _log(log_fn, "INFO", f"A1 카드 모션 배경 사진 ← {src} · '{q}' · {credit[:120]}")
            return str(out)
    except Exception as err:  # noqa: BLE001 — 어떤 실패도 렌더를 막지 않는다(그라데이션 폴백)
        _log(log_fn, "WARN", f"A1 카드 모션 배경 실패(그라데이션 폴백): {type(err).__name__}: {str(err)[:100]}")
    return ""


def _card3_backdrop_query(title: str) -> str:
    """주제 제목 → 검색어(특수문자·날짜 제거 · 앞 4어절 최대 30자)."""
    s = re.sub(r"[^\w가-힣 ]+", " ", str(title or ""))
    s = re.sub(r"\d{4}\s*년|\d{1,2}\s*월|\d{1,2}\s*일", " ", s)
    words = [w for w in s.split() if w]
    return " ".join(words[:4])[:30].strip()


def _card3_backdrop_queries(title: str) -> list[str]:
    """검색어 후보 — ① 한글 제목 그대로 ② KO_EN 사전으로 주제 낱말을 영문으로 옮긴 것(중복 제거).
    Pexels·Pixabay 의 한글 검색 결과가 비면 영문 검색어로 한 번 더 시도한다."""
    out: list[str] = []
    ko = _card3_backdrop_query(title)
    if ko:
        out.append(ko)
    low = str(title or "")
    words: list[str] = []
    for k, v in KO_EN:
        if k and k in low and v:
            for w in str(v).split():
                if w not in words:
                    words.append(w)
    en = " ".join(words)[:40].strip()
    if en and en not in out:
        out.append(en)
    return out


def _card3_backdrop_fetch(url: str, headers: dict, timeout: float = 6.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "lab-studio-card3/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(4000000)


def _life_card_pad(card_path: Path, out: Path, bg=(247, 246, 241)) -> bool:
    """생활 카드를 1080×1920 세로 캔버스에 맞춘다.
    2026-12-25 CT — 4:5(1080×1350) 카드를 상단(0)에 붙여 하단 낭독 자막 박스와 겹치지 않게 했다.
    2027-01-02 OP(v5) — 카드 자체가 1080×1920 풀프레임(검정 여백 0)이라 그대로 전체 복사된다(좌표·호환 유지)."""
    try:
        with Image.open(card_path) as im:
            card = im.convert("RGB")
        canvas = Image.new("RGB", (1080, 1920), bg)
        canvas.paste(card, (max(0, (1080 - card.width) // 2), 0))
        canvas.save(out, "JPEG", quality=95)
        return _valid_image(out)
    except Exception:  # noqa: BLE001
        return False


def _ensure_life_card_images(script: dict, conf: dict, video_id: str, topic: str, outdir: Path,
                             manifest_path: Path, log_fn=None) -> list[dict]:
    """2026-12-24 CN — 오늘의 한 장 카드뉴스 7장: generate_life_card(표지·본문4·요약·마무리) → 1080×1920 scene_0N.jpg.
    2027-01-02 OP(v5) — 카드는 1080×1920 풀프레임(연한 아이보리 전체 배경 · 상단 연두 헤더 바)을 그대로 저장한다.

    2026-12-24 CN(v1.2): 실패한 장면은 match='mismatch' + 빈 path 로 남기고 여기서 끝낸다 — Commons·Pollinations·
    사진 풀 같은 대체 이미지 소싱은 부르지 않는다(이미지 소싱 0). produce_video 가 cardnews_render_failed(deterministic)
    로 차단한다.
    """
    import mw_pillow_chart as _pc
    cn = script.get("cardnews") if isinstance(script.get("cardnews"), dict) else {}
    # 2026-12-24 CN(v1.3) — CN-6 검증과 같은 기준(name·date 둘 다 있는 항목만): name 만 있는 항목을 첫 출처로 골라 날짜가 빠지는 간극 제거
    sources = [x for x in (cn.get("sources") or []) if isinstance(x, dict)
               and str(x.get("name") or "").strip() and str(x.get("date") or "").strip()]
    news_src = script.get("news_source") if isinstance(script.get("news_source"), dict) else {}
    src_name = str((sources[0] if sources else {}).get("name") or news_src.get("name") or "")
    src_date = str((sources[0] if sources else {}).get("date") or news_src.get("date") or "")
    cover = cn.get("cover") if isinstance(cn.get("cover"), dict) else {}
    cards = [c if isinstance(c, dict) else {} for c in (cn.get("cards") or [])]
    summary = [str(x).strip() for x in (cn.get("summary") or [])]
    cta = cn.get("cta_sns") if isinstance(cn.get("cta_sns"), dict) else {}
    total = int(_pc.LIFE_CARD_TOTAL)
    specs = ([("cover", cover)] + [("body", c) for c in cards[:4]]
             + [("summary", {"summary": summary}),
                ("cta", {"line": cta.get("line"), "source_name": src_name, "source_date": src_date})])
    outdir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    for i, (kind, data) in enumerate(specs, 1):
        card_path = outdir / f"life_card_{i:02d}.jpg"
        out = outdir / f"scene_{i:02d}.jpg"
        rec = {"scene": i, "path": "", "source": "chart", "prompt": ("life_card " + kind)[:240], "credit": "", "match": ""}
        try:
            ev = _pc.generate_life_card(kind, data, card_path, index=i, total=total)
            if _life_card_pad(card_path, out):
                rec.update({"path": str(out), "match": "verified", "credit": "자체 카드뉴스 — 출처 " + src_name,
                            "chart": {k: ev.get(k) for k in ("type", "parameters", "answer", "prompt_hint",
                                                              "template_version", "seed", "sha256", "motion")}})
            else:
                rec["match"] = "mismatch"
        except Exception as error:  # noqa: BLE001
            _log(log_fn, "WARN", f"A1 생활 카드 생성 실패 {video_id[:8]} #{i} ({kind}): {str(error)[:140]}")
            rec["match"] = "mismatch"
        if rec["path"]:
            _log(log_fn, "INFO", f"A1 장면 이미지 {video_id[:8]} #{i} ← life_card {kind}")
        results.append(rec)
    try:
        manifest_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return results


def ensure_scene_images(script: dict, conf: dict, video_id: str, topic: str, log_fn=None,
                        force: bool = False, pre_images: list | None = None, alt: bool = False) -> list[dict]:
    """장면 전부에 이미지 1장씩 확보 → manifest(list) 반환. 같은 video_id 면 재사용(재렌더·재시도).

    pre_images: 대표님이 제공/편집한 실사 컷 경로 목록(custom_sources, 2026-12-19 오늘의 한 장 2탄 전신) —
    있으면 자동 소싱(Wikimedia·Pollinations·pool) 대신 이 파일들을 장면 순서대로 그대로 쓴다
    (1080×1920 세로 크롭 → scene_0N.jpg, source='pool', match='verified', custom=True).
    """
    global _CROP_MODE
    _policy0 = (conf or {}).get("image_policy") or IMAGE_POLICY.get((conf or {}).get("key") or "", {})
    _CROP_MODE = str(_policy0.get("crop_mode") or "pad")   # 2026-12-22 SH-1: custom_source 분기보다 먼저 채널 crop_mode 설정(아래 중복 블록 삭제)
    scenes = script.get("scenes") or []
    _reuse_topic = image_reuse_key() == "topic"
    # 2027-01-02 P4 — IMAGE_REUSE_KEY=topic: 같은 채널·주제 폴더에서 '검증 통과 + 장면 해시 일치' 이미지만 재사용
    outdir = _topic_reuse_dir(conf, topic) if _reuse_topic else ASSET_ROOT / str(video_id)
    manifest_path = outdir / "images.json"
    _prev_verified: dict = {}
    if _reuse_topic and not force and manifest_path.exists():
        try:
            for _r in (json.loads(manifest_path.read_text(encoding="utf-8")) or []):
                if isinstance(_r, dict) and str(_r.get("match") or "") == "verified" and str(_r.get("path") or "") \
                        and Path(str(_r.get("path"))).exists():
                    _prev_verified[int(_r.get("scene") or 0)] = _r
        except Exception:  # noqa: BLE001
            _prev_verified = {}
    if not force and manifest_path.exists() and not _reuse_topic:
        try:
            saved = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(saved, list) and len(saved) == len(scenes) and all(
                (not r.get("path")) or Path(r["path"]).exists() for r in saved
            ):
                return saved
        except Exception:  # noqa: BLE001
            pass
    custom = [str(p).strip() for p in (pre_images or []) if str(p or "").strip()]
    custom = [p for p in custom if Path(p).is_file()]
    if custom and scenes:
        outdir.mkdir(parents=True, exist_ok=True)
        results: list[dict] = []
        for i, sc in enumerate(scenes):
            prompt = build_prompt(sc, conf, str(topic or ""), i)
            if i >= len(custom):
                # 사진 수 < 장면 수 — 반복 배치하지 않고 빈 장면으로 둔다(match='none' → 렌더 전 차단)
                results.append({"scene": i + 1, "path": "", "source": "none", "prompt": prompt[:240],
                                "credit": "", "match": "none", "custom": True})
                continue
            src_path = Path(custom[i])
            out = outdir / f"scene_{i + 1:02d}.jpg"
            rec = {"scene": i + 1, "path": "", "source": "pool", "prompt": prompt[:240],
                   "credit": f"custom_source ({src_path.name})", "match": "custom_ok", "custom": True}
            try:
                with Image.open(src_path) as _src_im:
                    _w, _h = _src_im.size
                rec["aspect"] = round(_w / max(1, _h), 3)
                rec["wide"] = bool((_w / max(1, _h)) > 1.2)
            except Exception:  # noqa: BLE001
                pass
            try:
                _raw = Image.open(src_path).convert("RGB")
                if _CROP_MODE == "pad_full":
                    # 2026-12-26 SF — 쇼핑 2채널: 1080×1920 이중 패드 금지 · 원본 비율 그대로(최대 1080) 저장
                    #   → comma_shorts_layout 사진 창(920×976)이 contain 으로 한 번만 패드한다(상품 전체 보임 유지·확대)
                    _raw.thumbnail((1080, 1920), Image.LANCZOS)
                    im = _raw
                else:
                    im = _to_vertical(_raw, _CROP_MODE)
                im.save(out, "JPEG", quality=92, optimize=True)
                if _valid_image(out):
                    rec["path"] = str(out)
            except Exception:  # noqa: BLE001 - 변환 실패 시 원본 경로 그대로 쓴다
                pass
            if not rec["path"]:
                rec["path"] = str(src_path)
            _log(log_fn, "INFO", f"A1 장면 이미지 {video_id[:8]} #{i + 1} ← custom_source {src_path.name}")
            results.append(rec)
        try:
            manifest_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass
        return results
    # ---- 2026-12-24 N8a: 뮤즈 scene_shots 가 있으면 뉴스 2채널 혼합 배치(shot 별 분기 · 자동 승인 사진 풀 우선) ----
    if isinstance(script.get("scene_shots"), list) and script.get("scene_shots") and scenes \
            and str((conf or {}).get("key") or "") in ("lighthouse", "vector"):
        return _ensure_news_scene_images(script, conf, video_id, topic, outdir, manifest_path, log_fn)
    # ---- 2026-12-21: 등대지기 뉴스 — 공식 포스터 대신 기사 사실 + 출처 표기 Pillow 인포그래픽 ----
    news_src = script.get("news_source") if isinstance(script.get("news_source"), dict) else None
    if str((conf or {}).get("key") or "") == "lighthouse" and (news_src or script.get("card_required")) and scenes:
        if not news_src:
            news_src = {"name": "정부·공공기관 발표", "date": str(script.get("card_source_date") or "")}
        try:
            import mw_pillow_chart as _pc2
        except Exception as error:  # noqa: BLE001
            _log(log_fn, "WARN", f"mw_pillow_chart 불러오기 실패: {str(error)[:120]}")
        else:
            outdir.mkdir(parents=True, exist_ok=True)
            facts = [str(sc.get("text") or sc.get("tts") or "") for sc in scenes] or [str(topic or "")]
            res = []
            for i, sc in enumerate(scenes):
                out = outdir / f"scene_{i + 1:02d}.jpg"
                rec = {"scene": i + 1, "path": "", "source": "chart", "prompt": build_prompt(sc, conf, str(topic or ""), i)[:240], "credit": "", "match": ""}
                try:
                    ev = _pc2.generate_news_infographic(str(script.get("title") or topic or ""), [facts[i] if i < len(facts) else facts[-1]] + facts[:2],
                                                         str(news_src.get("name") or ""), str(news_src.get("date") or ""), out, index=i + 1, total=len(scenes))
                    ok = out.exists() and out.stat().st_size >= 4000
                    rec.update({"path": str(out) if ok else "", "match": "verified" if ok else "mismatch",
                                "credit": "자체 인포그래픽 — 출처 " + str(news_src.get("name") or "") + " · " + str(news_src.get("date") or ""),
                                "chart": {k: ev.get(k) for k in ("type", "parameters", "answer", "prompt_hint", "template_version", "seed", "sha256")}})
                except Exception as error:  # noqa: BLE001
                    _log(log_fn, "WARN", f"A1 인포그래픽 생성 실패 {video_id[:8]} #{i + 1}: {str(error)[:140]}")
                res.append(rec)
            try:
                manifest_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError:
                pass
            return res
    # ---- 2026-12-24 CN: 오늘의 한 장(가끔) — 생활 카드뉴스 7장(1080×1350) → 1080×1920 패드 ----
    if str((conf or {}).get("key") or "") == "gakkeum" and isinstance(script.get("cardnews"), dict) and scenes:
        return _ensure_life_card_images(script, conf, video_id, topic, outdir, manifest_path, log_fn)
    # ---- 2026-12-20 모듈 3: 눈깜빡(nyunkkambbak) — Pillow 착시 도표 직접 생성(실사 소싱 대신) ----
    if str((conf or {}).get("key") or "") == "nyunkkambbak" and scenes:
        try:
            import mw_pillow_chart as _pc
        except Exception as error:  # noqa: BLE001
            _log(log_fn, "WARN", f"mw_pillow_chart 불러오기 실패: {str(error)[:120]}")
        else:
            outdir.mkdir(parents=True, exist_ok=True)
            seed = int(hashlib.sha1(f"{video_id}-chart".encode("utf-8")).hexdigest()[:8], 16) % 1_000_000
            chart_type = str(script.get("chart_type") or "").strip()
            if chart_type not in _pc.chart_types():   # 2026-12-21: 대본 단계에서 확정한 착시 종류를 그대로 쓴다
                chart_type = _pc.pick_chart(str(topic or ""), str(script.get("title") or ""), seed=seed)
            results: list[dict] = []
            for i, sc in enumerate(scenes):
                out = outdir / f"scene_{i + 1:02d}.jpg"
                prompt = build_prompt(sc, conf, str(topic or ""), i)
                rec = {"scene": i + 1, "path": "", "source": "chart", "prompt": prompt[:240], "credit": "", "match": ""}
                try:
                    if i == 0:
                        ev = _pc.generate_chart_zoom(chart_type, out, seed=seed, cut=1)      # 1컷 훅 도표(2컷과 같은 1.0배 전체)
                    elif i == 1:
                        ev = _pc.generate_chart(chart_type, out, seed=seed)                  # 2컷 응시 도표(중앙 응시점)
                    else:
                        ev = _pc.generate_chart_zoom(chart_type, out, seed=seed, cut=2)      # 3컷 결과 확인 화면
                    problems = _pc.validate_evidence(ev, str(out))
                    _chart_credit = (("AI chart (" if bool((conf or {}).get("english")) else "AI 도표(") + str(ev.get("type") or "") + ")")
                    rec.update({"path": str(out) if out.exists() else "",
                                "credit": _chart_credit,
                                "match": "verified" if not problems else "mismatch",
                                "chart": {"type": ev.get("type"), "parameters": ev.get("parameters"),
                                          "answer": ev.get("answer"), "prompt_hint": ev.get("prompt_hint"),
                                          "template_version": ev.get("template_version"), "seed": ev.get("seed"),
                                          "sha256": ev.get("sha256")}})
                    if problems:
                        _log(log_fn, "WARN", f"A1 도표 검증 문제 {video_id[:8]} #{i + 1}: " + ",".join(problems))
                except Exception as error:  # noqa: BLE001
                    _log(log_fn, "WARN", f"A1 도표 생성 실패 {video_id[:8]} #{i + 1}: {str(error)[:140]}")
                if rec["path"]:
                    _log(log_fn, "INFO", f"A1 장면 이미지 {video_id[:8]} #{i + 1} ← chart {chart_type}")
                results.append(rec)
            try:
                manifest_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError:
                pass
            return results
    # 2026-12-22 SH-1: _CROP_MODE 설정은 ensure_scene_images 초입으로 이동(중복 선언 제거)

    if Image is None:
        _log(log_fn, "WARN", "PIL 없음 — 장면 이미지를 만들 수 없습니다")
        return [{"scene": i + 1, "path": "", "source": "none", "prompt": "", "credit": ""} for i in range(len(scenes))]

    outdir.mkdir(parents=True, exist_ok=True)
    topic = str(topic or "")
    results: list[dict] = []
    used_titles: set[str] = set()
    policy = (conf or {}).get("image_policy") or IMAGE_POLICY.get((conf or {}).get("key") or "", {})
    allow_svg = bool(policy.get("allow_svg"))
    allow_pollinations = bool(policy.get("allow_pollinations", True))
    reuse_zoom_ok = bool(policy.get("reuse_zoom_ok"))
    _stage_cap_min = image_stage_max_min()      # 2027-01-02 P4 — 0 이면 OFF(현행)
    _stage_t0 = time.time()
    for i, sc in enumerate(scenes):
        out = outdir / f"scene_{i + 1:02d}.jpg"
        prompt = build_prompt(sc, conf, topic, i)
        rec = {"scene": i + 1, "path": "", "source": "none", "prompt": prompt[:240], "credit": ""}
        _sha = _scene_hash(conf, topic, sc, i, prompt) if _reuse_topic else ""
        _pv = _prev_verified.get(i + 1) if _reuse_topic else None
        if _pv is not None and not force and str(_pv.get("scene_sha") or "") == _sha:
            # 2027-01-02 P4 — 주제 재사용: 검증 통과 + 장면 해시 일치분만 다시 쓴다(Vision 재검증 생략)
            rec.update({"path": str(_pv.get("path")), "source": "reused", "match": "verified", "pool_verified": True,
                        "scene_sha": _sha})
            if _pv.get("credit"):
                rec["credit"] = _pv.get("credit")
            _log(log_fn, "INFO", f"A1 장면 이미지 {video_id[:8]} #{i + 1} ← reused(topic 검증통과)")
            results.append(rec)
            continue
        if _reuse_topic and _pv is not None and not force:
            _log(log_fn, "INFO", f"A1 장면 재사용 해시 불일치 — 재생성 {video_id[:8]} #{i + 1}")
        if _stage_cap_min and (time.time() - _stage_t0) > _stage_cap_min * 60:
            # 2027-01-02 P4 — 이미지 단계 상한 초과: 다음 장면 이미지 시도 전에 중단 → 일시 보류(transient)
            _log(log_fn, "WARN", f"A1 이미지 단계 상한 초과 — 중단·보류 {video_id[:8]} #{i + 1} (>{_stage_cap_min}분)")
            try:
                manifest_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError:
                pass
            raise ImageStageTimeout(f"image_stage_timeout {video_id[:8]} after {int(time.time() - _stage_t0)}s")
        if not force and not _reuse_topic and out.exists() and _valid_image(out):
            rec["path"] = str(out)
            rec["source"] = "reused"
            results.append(rec)
            continue
        seed = int(hashlib.sha1(f"{video_id}-{i}".encode("utf-8")).hexdigest()[:8], 16) % 1_000_000
        # ① Wikimedia Commons 실사(빠름·무료) → ② Pollinations 무료 AI(45초 1장 한도라 느림) → ③ 로컬 실사 풀
        zoom_mode = ("", "center", "periphery")[i % 3] if reuse_zoom_ok else ""
        got = _from_commons(build_queries(sc, conf, topic, i, alt=alt), out, skip=used_titles, scene=sc, topic=topic,
                            allow_svg=allow_svg, reuse_ok=reuse_zoom_ok, zoom_mode=zoom_mode, alt=alt)
        if got:
            rec.update(path=str(out), **got)
            rec.setdefault("match", "")
            ct = str(got.get("credit") or "")
            if " — " in ct and not got.get("reused"):
                used_titles.add(ct.split(" — ")[-1].rsplit(" (", 1)[0])
        elif allow_pollinations and _from_pollinations(prompt, seed, out):
            rec.update(path=str(out), source="pollinations")
        else:
            got = _from_pool(conf.get("key") or "", i, out)
            if got:
                rec.update(path=str(out), **got)
        if rec["path"]:
            _log(log_fn, "INFO", f"A1 장면 이미지 {video_id[:8]} #{i + 1} ← {rec['source']}")
        else:
            _log(log_fn, "WARN", f"A1 장면 이미지 실패 {video_id[:8]} #{i + 1} — 그라데이션으로 렌더")
        if _reuse_topic:
            rec["scene_sha"] = _sha
        results.append(rec)
    try:
        manifest_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return results
