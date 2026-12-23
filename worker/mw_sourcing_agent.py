# -*- coding: utf-8 -*-
"""Lab Studio 소싱 에이전트 헬퍼 모듈 (카테고리 필터·요청 파싱·브라우저 도구·환율·키워드 생성).

주요 기능:
- category_ok: 채널별 카테고리 필터링
- parse_request: 소싱 태스크 요청 파싱
- browser_tool: 브라우저 도구 실행기
- fx_rate: 환율 조회 (USD/CNY → KRW)
- generate_keywords: 채널별 키워드 생성
"""
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.parse
from datetime import datetime, timedelta
from mw_core import log, lit, KST
from mw_gemini import call_gemini

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BROWSER_PATH = os.path.join(ROOT, "worker", "mw_sourcing_browser.py")
SOURCING_MODEL = "gemini-3.5-flash-lite"
FX_CACHE = os.path.join(ROOT, "worker", "state", "fx_cache.json")

from mw_channel_config import SOURCING_CATEGORY_KEYWORDS, SOURCING_CATEGORY_BLOCK, sourcing_categories, normalize_sourcing_category, resale_exclude_match
DEFAULT_KEYWORDS = {
    "commafinds": ["캠핑 장비", "낚시 용품", "백패킹 소품", "차량 용품", "바이크 용품"],
    "comma": ["올리브영 뷰티", "반려견 용품"]
}


def categories_from_settings(db=None) -> dict:
    """채널별 소싱 카테고리 — public.lab_settings(sourcing.categories) 우선, 없으면 코드 기본값(SOURCING_CATEGORIES)."""
    from mw_channel_config import SOURCING_CATEGORIES
    base = {ch: list(SOURCING_CATEGORIES.get(ch) or ()) for ch in ("comma", "commafinds")}
    if db is not None:
        try:
            from mw_settings import get_setting
            val = get_setting(db, "sourcing.categories", None)
            if isinstance(val, dict):
                for ch in list(base):
                    picked = [str(x).strip() for x in (val.get(ch) or []) if str(x).strip()] if isinstance(val.get(ch), list) else []
                    if picked:
                        base[ch] = picked
        except Exception as error:  # noqa: BLE001 - 설정 읽기 실패는 기본값으로
            log("INFO", f"sourcing.categories 설정 읽기 생략(기본값): {str(error)[:100]}")
    return base


def top5_pool(db, ch: str, exclude_ids=None, limit: int = None) -> list[dict]:
    """합격 상품 TOP5 풀 — 설정 카테고리별 updated_at DESC·slug 상위 SOURCING_TOP_N 안에서 고른다(삭제·비활성 안 함)."""
    from mw_channel_config import SOURCING_TOP_N
    limit = int(limit or SOURCING_TOP_N)
    cats = list((categories_from_settings(db).get(ch) or []))
    excl = ", ".join(lit(x) for x in (exclude_ids or [])) or "''"
    try:
        from mw_channel_config import SOURCING_CATEGORY_FREE
        _free = bool(SOURCING_CATEGORY_FREE)
    except Exception:
        _free = False
    cat_filter = "" if (_free or not cats) else (" and cp.category in (" + ", ".join(lit(c) for c in cats) + ")")
    rows = db.q(
        "select * from (select cp.*, row_number() over (partition by cp.category order by cp.updated_at desc nulls last, cp.slug) rn "
        "from public.commerce_products cp where cp.channel = " + lit(ch) +
        " and cp.active = true and cp.detail_status = 'full' and cp.id::text not in (" + excl + ")" +
        " and cp.cost is not null and cp.cost > 0"
        " and jsonb_array_length(coalesce(cp.images,'[]'::jsonb)) >= 2"
        " and coalesce(cp.shipping_fee, -1) >= 0 and coalesce(cp.shipping_days,'') <> ''"
        " and coalesce(cp.origin,'') <> ''" + cat_filter + ") x where rn <= " + str(int(SOURCING_TOP_N)) +
        " order by updated_at desc nulls last, slug limit " + str(limit))
    return rows if isinstance(rows, list) else []

def category_ok(channel: str, text: str) -> bool:
    """채널별 카테고리 필터링."""
    text = (text or "").lower()
    categories = sourcing_categories(channel)
    if not categories:
        return False
    
    # 차단 키워드 확인
    for cat in categories:
        for block in SOURCING_CATEGORY_BLOCK.get(cat, ()):
            if block.lower() in text:
                return False
    
    # 허용 키워드 확인
    for cat in categories:
        for allow in SOURCING_CATEGORY_KEYWORDS.get(cat, ()):
            if allow.lower() in text:
                return True
    return False

def classify_category(channel: str, text: str) -> str:
    """허용 카테고리 중 텍스트에 맞는 정식 카테고리명 반환, 없으면 ""."""
    text = (text or "").lower()
    categories = sourcing_categories(channel)
    if not categories:
        return ""
    
    # 차단 키워드 확인
    for cat in categories:
        for block in SOURCING_CATEGORY_BLOCK.get(cat, ()):
            if block.lower() in text:
                return ""
    
    # 허용 키워드 확인
    for cat in categories:
        for allow in SOURCING_CATEGORY_KEYWORDS.get(cat, ()):
            if allow.lower() in text:
                return cat
    return ""

def is_sourcing_task(task: dict) -> bool:
    """소싱 태스크 여부 판정."""
    desc = (task.get("description") or "").lower()
    title = (task.get("title") or "").lower()
    return (
        "[sourcing_task]" in desc or
        "[소싱" in title or
        "[실전 소싱]" in title or
        "[소싱 보완]" in title
    )

def parse_request(task: dict) -> dict:
    """소싱 요청 파싱."""
    # 기본값
    result = {
        "channel": [],
        "need": 2,
        "slugs": [],
        "plan_b_allowed": os.environ.get("LAB_SOURCING_PLAN_B", "1") == "1",
        "source": "task"
    }
    
    # description에서 JSON 파싱 시도
    desc = task.get("description") or ""
    if "[SOURCING_TASK]" in desc:
        try:
            json_part = desc.split("[SOURCING_TASK]")[-1].strip()
            marker = json.loads(json_part)
            if isinstance(marker, dict):
                if "channel" in marker:
                    result["channel"] = (
                        [marker["channel"]] 
                        if isinstance(marker["channel"], str) 
                        else list(marker["channel"])
                    )
                if "need" in marker:
                    result["need"] = int(marker["need"])
                if "slugs" in marker:
                    result["slugs"] = list(marker["slugs"])
                if "plan_b_allowed" in marker:
                    result["plan_b_allowed"] = bool(marker["plan_b_allowed"])
                if "source" in marker:
                    result["source"] = str(marker.get("source") or "task")
                return result
        except (json.JSONDecodeError, ValueError):
            pass
    
    # 제목에서 채널 추론
    title = (task.get("title") or "").lower()
    if "쉼표 직구템" in title or "쉼표 직구템" in desc:
        result["channel"] = ["commafinds"]
    elif "쉼표의자리" in title or "쉼표의자리" in desc:
        result["channel"] = ["comma"]
    else:
        result["channel"] = ["comma"]  # 기본값
    
    return result

def browser_tool(tool: str, params: dict) -> dict:
    """브라우저 도구 실행기."""
    temp_path = None
    try:
        # 임시 파일에 작업 내용 기록
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        ) as f:
            temp_path = f.name
            json.dump({"tool": tool, "params": params}, f, ensure_ascii=False)
        
        # 브라우저 도구 실행
        proc = subprocess.run(
            [sys.executable, BROWSER_PATH, "--job", temp_path],
            timeout=90,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace"
        )
        
        # 결과 파싱
        lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        if lines:
            return json.loads(lines[-1])
        return {"ok": False, "error": "empty output"}
    
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}
    
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except:
                pass

def fx_rate(currency: str) -> dict | None:
    """환율 조회 (USD/CNY → KRW)."""
    # 캐시 확인
    if os.path.exists(FX_CACHE):
        try:
            with open(FX_CACHE, encoding="utf-8") as f:
                cache = json.load(f)
            if datetime.fromisoformat(cache["fetched_at"]) > datetime.now(KST) - timedelta(hours=24):
                return cache
        except:
            pass
    
    # 새로 조회
    url = os.environ.get("LAB_FX_URL") or "https://open.er-api.com/v6/latest/USD"
    try:
        with urllib.request.urlopen(url, timeout=10) as res:
            data = json.load(res)
            if data.get("result") != "success":
                raise ValueError("API failed")
            
            rates = data["rates"]
            usd_krw = rates["KRW"]
            cny_krw = usd_krw / rates["CNY"]
            
            result = {
                "source": "open.er-api.com",
                "fetched_at": datetime.now(KST).isoformat(),
                "USD_KRW": usd_krw,
                "CNY_KRW": cny_krw,
                "rate_url": url
            }
            
            # 캐시 저장
            os.makedirs(os.path.dirname(FX_CACHE), exist_ok=True)
            with open(FX_CACHE, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False)
            
            return result
    
    except Exception as e:
        log("warn", f"FX rate fetch failed: {str(e)[:200]}")
        if os.path.exists(FX_CACHE):  # 캐시 폴백
            try:
                with open(FX_CACHE, encoding="utf-8") as f:
                    return json.load(f)
            except:
                pass
        return None

SOURCING_NEED_MAX = 5
SOURCING_KEYWORD_MAX = 14
SOURCING_GRADE_FALLBACK_COMP = 20.0


def _cfg(name, default):
    try:
        import mw_channel_config as _cc
        return getattr(_cc, name, default)
    except Exception:
        return default


def _norm_ws(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _match_cat(ch, text):
    try:
        return classify_category(ch, text) or ""
    except Exception:
        return ""


def _derive_keywords(ch, cats, titles, trend_keywords, limit=8, guidance=""):
    """수집한 실제 상품명·트렌드 키워드에서 '특징+품목' 세부 키워드를 뽑는다(무료 Gemini 1회 → 규칙 폴백)."""
    blocked = sorted({b for c in cats for b in SOURCING_CATEGORY_BLOCK.get(c, ())})[:15]
    sample_titles = [str(t)[:80] for t in titles[:30] if str(t).strip()]
    sample_trend = list(dict.fromkeys([str(k) for k in trend_keywords if str(k).strip()]))[:20]
    prompt = (
        "아래는 오늘 네이버 쇼핑 인기 상품명과 트렌드 검색어다. 이 안에 실제로 나오는 '특징+품목' 형태의 한국어 세부 검색어를 "
        + str(limit) + "개 뽑아 JSON 배열로만 답하라.\n"
        "규칙: ① 2단어 이상(가능하면 3어절), ② 대분류 이름(" + ", ".join(cats) + ") 그대로 금지, "
        "③ 브랜드명 단독 금지, ④ 상품명에 없는 단어 창작 금지, ⑤ 사입 불가 품목(신선·냉동식품·김치·과메기·육류·해산물·과일·채소·반찬·밀키트 / 의약품·건기식·영양제 / 주류·담배 / 통관금지·위험물) 키워드 금지"
        + (" ⑥ 제외 단어: " + ", ".join(blocked) if blocked else "") + ".\n"
        "상품명:\n- " + "\n- ".join(sample_titles) + "\n트렌드 검색어: " + ", ".join(sample_trend)
    )
    if guidance:   # 2026-12-23: 채널의 최신 활성 지침(topic) — 비어 있으면 프롬프트 원문 그대로
        prompt += "\n채널 지침: " + guidance
    try:
        text = call_gemini(SOURCING_MODEL, "너는 Lab Studio 쇼핑 소싱 담당 모아다.", prompt)
        m = re.search(r"\[.*?\]", text or "", re.S)
        if m:
            arr = json.loads(m.group())
            if isinstance(arr, list):
                kws = [_norm_ws(x) for x in arr if isinstance(x, str) and _norm_ws(x)]
                kws = [k for k in kws if len(k.split()) >= 2 and not resale_exclude_match(k)]
                if kws:
                    return kws[:12]
    except Exception as e:
        log("warn", "세부 키워드 생성 실패(규칙 폴백): " + str(e)[:160])
    out = []
    for t in sample_titles + sample_trend:
        toks = [w for w in re.findall(r"[가-힣A-Za-z0-9]+", str(t)) if len(w) >= 2 and not w.isdigit()]
        if len(toks) >= 3:
            for n in (3, 2):
                cand = " ".join(toks[-n:])
                if len(cand) >= 4 and cand not in out:
                    out.append(cand)
                    break
        if len(out) >= 12:
            break
    return out[:12]


def _collect_candidates(ch, cats, counts):
    """아이템스카우트 트렌드 표·데이터랩 인기검색어·네이버 쇼핑 검색으로 채널 카테고리 후보를 모은다."""
    titles, trend_kws, log_bits = [], [], []
    datalab_map = _cfg("SOURCING_CATEGORY_DATALAB", {}) or {}
    seeds_map = _cfg("SOURCING_CATEGORY_SEEDS", {}) or {}
    free_mode = bool(_cfg("SOURCING_CATEGORY_FREE", False))
    tr = _call("itemscout_trend", {}, counts)
    rows = ((tr.get("data") or {}).get("rows") or []) if tr.get("ok") else []
    for row in rows:
        kw = _norm_ws(row.get("keyword"))
        if not kw:
            continue
        if free_mode or _match_cat(ch, str(row.get("category") or "") + " " + kw):
            trend_kws.append({"keyword": kw, "period": row.get("period"), "basis_at": row.get("basis_at"),
                              "rank": row.get("rank"), "search_count": row.get("search_count"),
                              "product_count": row.get("product_count"), "competition": row.get("competition"),
                              "category": row.get("category")})
    log_bits.append("trend=%d" % len(trend_kws))
    for cat in cats:
        cid = str(datalab_map.get(cat) or "").strip()
        if not cid:
            continue
        dl = _call("naver_datalab_keywords", {"cid": cid}, counts)
        if not dl.get("ok"):
            log_bits.append("datalab_fail:" + str(dl.get("error"))[:40])
            continue
        for k in ((dl.get("data") or {}).get("keywords") or [])[:20]:
            kw = _norm_ws(k.get("keyword"))
            if kw:
                trend_kws.append({"keyword": kw, "period": "datalab", "basis_at": "", "rank": k.get("rank"),
                                  "search_count": None, "product_count": None, "competition": None, "category": cat})
    seeds = []
    for cat in cats:
        for s in (seeds_map.get(cat) or ()):
            if s not in seeds:
                seeds.append(s)
    for s in seeds[:4]:
        ns = _call("naver_shopping_search", {"keyword": s, "limit": 20}, counts)
        items = ((ns.get("data") or {}).get("items") or []) if ns.get("ok") else []
        for it in items:
            t = _norm_ws(it.get("title"))
            if len(t) >= 6:
                titles.append(t)
    log_bits.append("titles=%d" % len(titles))
    return {"titles": titles, "trend": trend_kws, "log": log_bits}


def _build_detail_keywords(ch, cats, collected, limit=SOURCING_KEYWORD_MAX, guidance=""):
    """대분류 문자열을 제외한 2단어 이상 세부 키워드 후보 목록(중복 제거)."""
    out = []
    free_mode = bool(_cfg("SOURCING_CATEGORY_FREE", False))
    cat_names = set()
    for c in cats:
        c0 = _norm_ws(c)
        cat_names.update({c0, c0.replace("/", " "), c0.replace("/", "")})
    raw = [t.get("keyword") for t in (collected.get("trend") or [])]
    raw.extend(_derive_keywords(ch, cats, collected.get("titles") or [],
                                [t.get("keyword") for t in (collected.get("trend") or [])], 8, guidance=guidance))
    blocked_words = sorted({b for c in SOURCING_CATEGORY_BLOCK for b in SOURCING_CATEGORY_BLOCK.get(c, ())})
    for kw in raw:
        k = _norm_ws(kw)
        if not k or k in out or "/" in k or k in cat_names:
            continue
        if len(k) < 2:
            continue
        if resale_exclude_match(k):
            continue
        if any(b in k.lower() for b in blocked_words):
            continue
        if not free_mode and not category_ok(ch, k):
            continue
        out.append(k)
        if len(out) >= 30:
            break
    out.sort(key=lambda k: (len(k.split()), len(k)))
    return out[:limit]


def _download_images(slug, urls):
    """이미지 내려받기 — 알리 썸네일 주소(_220x220…·.avif)는 원본(/kf/<id>.png|jpg)으로 바꿔 받고, 4KB~3MB·jpg/png/RIFF 매직 통과분만 hub-img/에 저장(최대 4장)."""
    saved_images = []
    img_dir = os.path.join(ROOT, "hub-img")
    os.makedirs(img_dir, exist_ok=True)
    cands = []
    for url in urls or []:
        u = str(url or "").strip()
        if not u.startswith("http"):
            continue
        cands.append(u)
        m = re.match(r"^(https?://[^/]+/kf/[^_]+(?:\.(?:jpg|jpeg|png|webp))?)_", u)
        if m:
            cands.append(m.group(1))
        if ".avif" in u and u.split("?")[0].endswith(".avif"):
            cands.append(u.split("?")[0][:-5])
    seen = set()
    for u in cands:
        if len(saved_images) >= 4:
            break
        if u in seen:
            continue
        seen.add(u)
        try:
            img_req = urllib.request.Request(u, headers={"User-Agent": "lab-studio-sourcing/1.0"})
            with urllib.request.urlopen(img_req, timeout=10) as res:
                img_data = res.read()
            if not (4000 <= len(img_data) <= 3200000):
                continue
            magic = img_data[:4]
            if magic.startswith(b"\xff\xd8"):
                ext = ".jpg"
            elif magic.startswith(b"\x89PNG"):
                ext = ".png"
            elif magic.startswith(b"RIFF"):
                ext = ".webp"
            else:
                continue
            rel = "hub-img/%s-%d%s" % (slug, len(saved_images) + 1, ext)
            with open(os.path.join(ROOT, rel), "wb") as f:
                f.write(img_data)
            saved_images.append(rel)
        except Exception:
            continue
    return saved_images


def _naver_image_variants(image_url):
    """네이버 쇼핑 이미지 URL(main_<그룹>/<상품>.N.jpg)에서 다컷 이미지 후보(원본 + 1~5번)를 만든다."""
    urls = []
    u = str(image_url or "").strip()
    if u:
        urls.append(u)
    m = re.search(r"(https://shopping-phinf\.pstatic\.net/main_\d+/\d+)(?:\.\d+)?\.jpg", u)
    if m:
        base = m.group(1)
        for n in range(1, 6):
            urls.append(base + ".%d.jpg?type=f300" % n)
    return urls


def _naver_product_match(ch, kw, items):
    """네이버 쇼핑 검색 결과에서 카테고리 일치 상품 1개 선택(구매·리뷰 많은 순)."""
    best, best_score = None, -1
    free_mode = bool(_cfg("SOURCING_CATEGORY_FREE", False))
    for it in items or []:
        title = str(it.get("title") or "")
        if not free_mode and not _match_cat(ch, title + " " + kw):
            continue
        score = (it.get("purchase_count") or 0) + (it.get("review_count") or 0) * 10
        if re.search(r"\.\d{1,2}\.jpg", str(it.get("image_url") or "")):
            score += 1000000
        if score > best_score:
            best, best_score = it, score
    return best


def _domeggook_cost(kw, counts, naver_title="", naver_price=0):
    """도매꾹 비로그인 검색으로 네이버 상품과 같은 품목·용량인 최저 도매가(원가)를 찾는다(2026-12-22 SC-R2: 키워드 전원 포함·용량 일치·부자재 제외)."""
    dg = _call("domeggook_search", {"keyword": kw}, counts)
    rows = dg.get("data") if isinstance(dg.get("data"), list) else []
    ktoks = {w for w in re.findall(r"[가-힣A-Za-z0-9]+", kw) if len(w) >= 2}
    ntoks = {w for w in re.findall(r"[가-힣A-Za-z0-9]+", str(naver_title or "")) if len(w) >= 2}
    size_re = r"\d+(?:\.\d+)?(?:ml|g|kg|매|개|쪽|입|회분)"
    nsizes = set(re.findall(size_re, str(naver_title or "").lower().replace(" ", "")))
    bad = ("재료", "부자재", "공병", "용기", "키링", "만들기", "diy", "샘플", "증정", "스티커", "데코", "홀더", "파우치")
    best = None
    for item in rows:
        title = str(item.get("title") or "")
        price = item.get("price_krw")
        if not isinstance(price, (int, float)) or price <= 0:
            continue
        low = title.lower()
        if any(b in low for b in ("충전", "배터리", "무선", "usb", "led", "전기", "콘센트", "플러그")):
            continue
        if any(b in low for b in bad):
            continue
        itoks = {w for w in re.findall(r"[가-힣A-Za-z0-9]+", title) if len(w) >= 2}
        if not ktoks.issubset(itoks):
            continue
        if nsizes and not (nsizes & set(re.findall(size_re, low.replace(" ", "")))):
            continue
        overlap = len(ntoks & itoks)
        if overlap < 2:
            continue
        if naver_price and price < naver_price * 0.1:
            continue
        key = (overlap, -price)
        if best is None or key > best[0]:
            best = (key, {"source": "domeggook", "price_krw": int(price), "url": item.get("url") or "",
                          "title": title[:120]})
    return best[1] if best else None


def _draft_from_text(system, prompt):
    draft_text = call_gemini(SOURCING_MODEL, system, prompt)
    return json.loads(draft_text[draft_text.find("{"):draft_text.rfind("}") + 1])


def _call(tool: str, params: dict, counts: dict) -> dict:
    """도구 호출 상한 헬퍼 — counts["total"] >= 55 이거나 사이트별 카운트가 상한 이상이면 차단."""
    site_map = {
        "naver_datalab_keywords": "naver",
        "naver_shopping_search": "naver",
        "naver_trending": "naver",
        "itemscout_trend": "itemscout",
        "itemscout_keyword": "itemscout",
        "wholesale_1688": "1688",
        "domeggook_search": "domeggook",
        "aliexpress_search": "aliexpress",
        "aliexpress_product": "aliexpress",
        "temu_search": "temu",
    }
    site_caps = {"naver": 16, "itemscout": 32, "1688": 2, "domeggook": 14, "aliexpress": 12, "temu": 6}
    site = site_map.get(tool)  # None for tools not in site_map
    
    if counts["total"] >= 55 or (site and counts.get(site, 0) >= site_caps.get(site, 0)):
        return {"ok": False, "error": "tool_cap"}

    counts["total"] += 1
    if site:
        counts[site] = counts.get(site, 0) + 1
    return browser_tool(tool, params)

def run_sourcing_task(db, task, agent_key="moa"):
    """소싱 태스크 실행 파이프라인 (2026-12-21 개편: 실측 경로 수집 → 세부 키워드 역산 → 아이템스카우트 등급 검증 → 지표·원가·이미지 → 저장)."""
    from mw_cabinet import cabinet_mode
    if cabinet_mode():
        log("INFO", "자체 소싱 비활성(캐비넷 모드) — run_sourcing_task 건너뜀")
        return None
    task_id = str(task.get("id") or "")
    title = (task.get("title") or "").strip()
    req = parse_request(task)
    channels = [c for c in (req.get("channel") or []) if c in ("comma", "commafinds")] or ["comma"]
    need = min(SOURCING_NEED_MAX, max(1, int(req.get("need") or SOURCING_NEED_MAX)))
    grades_pass = tuple(_cfg("SOURCING_GRADES_PASS", ("최상", "좋음", "보통")))
    min_search = int(_cfg("SOURCING_MIN_SEARCH", 300))

    counts = {"total": 0, "naver": 0, "itemscout": 0, "1688": 0, "domeggook": 0, "aliexpress": 0, "temu": 0}
    blocked, needs_login, notes, saved = [], [], [], []
    pre_source_rerun = None

    for ch in channels:
        cats = list(categories_from_settings(db).get(ch) or [])
        collected = _collect_candidates(ch, cats, counts)
        notes.extend("%s:%s" % (ch, x) for x in collected.get("log") or [])
        _cg_guidance = ""
        try:   # 2026-12-23: 채널의 최신 활성 지침(topic) — 없으면 빈 문자열
            from mw_channel_guidance import hint as _cg_hint
            _cg_guidance = _cg_hint(db, ch, ("topic",))
        except Exception:  # noqa: BLE001
            _cg_guidance = ""
        keywords = _build_detail_keywords(ch, cats, collected, guidance=_cg_guidance)
        passed = []
        for kw in keywords:
            if len(passed) >= need + 15 or counts.get("itemscout", 0) >= 30:
                break
            isc = _call("itemscout_keyword", {"keyword": kw}, counts)
            if isc.get("needs_login"):
                needs_login.append("itemscout.io")
                break
            if not isc.get("ok"):
                blocked.append({"keyword": kw, "reason": "itemscout_fail:" + str(isc.get("error"))[:60]})
                continue
            kd = isc.get("data") or {}
            grade = kd.get("grade")
            sc = kd.get("search_count")
            comp = kd.get("competition")
            grade_fallback = not bool(grade)
            # 2026-12-21 대표님 완화(23:00): 트래픽 위주 — 등급이 '나쁨/아주나쁨'만 아니고 월 검색수 ≥ 하한이면 통과
            ok_grade = (grade not in ("나쁨", "아주나쁨"))
            ok_search = (sc is not None and sc >= min_search)
            metrics = {"keyword": kw, "grade": grade, "search_count": sc, "product_count": kd.get("product_count"),
                       "competition": comp, "grade_fallback": grade_fallback}
            if not ok_grade:
                blocked.append(dict(metrics, reason="competition_high"))
                continue
            if not ok_search:
                blocked.append(dict(metrics, reason="search_too_low"))
                continue
            passed.append(metrics)

        for m in passed:
            if len([x for x in saved if x.get("channel") == ch]) >= need:
                break
            kw = m["keyword"]
            kw_cat = _match_cat(ch, kw) or (cats[0] if cats else "")
            product = None
            if ch == "comma":
                ns = _call("naver_shopping_search", {"keyword": kw, "limit": 10}, counts)
                items = ((ns.get("data") or {}).get("items") or []) if ns.get("ok") else []
                pick = _naver_product_match(ch, kw, items)
                if not pick:
                    blocked.append({"keyword": kw, "reason": "no_naver_product"})
                    continue
                cost_info = _domeggook_cost(kw, counts, pick.get("title") or "", pick.get("price") or 0)
                cost = int(cost_info["price_krw"]) if cost_info else 0
                if not cost:
                    blocked.append({"keyword": kw, "title": pick.get("title"), "reason": "no_cost"})
                    continue
                _resale_hit = resale_exclude_match(str(pick.get("title") or ""))
                if _resale_hit:
                    blocked.append({"keyword": kw, "title": pick.get("title"), "reason": "resale_excluded:" + _resale_hit})
                    continue
                _dp = _call("fetch_page", {"url": pick.get("link") or ""}, counts) if pick.get("link") else {}
                _dp_text = str(((_dp.get("data") or {}).get("text") or "")).strip() if _dp.get("ok") else ""
                if len(_dp_text) < 80:
                    blocked.append({"keyword": kw, "title": pick.get("title"), "reason": "detail_page_missing"})
                    continue
                product = {
                    "source": "naver", "keyword": kw, "title": _norm_ws(pick.get("title")),
                    "link": pick.get("link") or "", "shipping_fee": pick.get("shipping_fee") or 0,
                    "cost": int(cost), "wholesale": cost_info,
                    "image_urls": _naver_image_variants(pick.get("image_url")),
                    "detail_text": ("상품명: %s\n가격: %s원\n배송비: %s\n평점: %s (리뷰 %s) · 구매 %s\n도매꾹: %s (%s원)\n상세페이지: %s" % (
                        pick.get("title"), pick.get("price"), pick.get("shipping_fee"), pick.get("rating"),
                        pick.get("review_count"), pick.get("purchase_count"),
                        (cost_info or {}).get("title"), cost, _dp_text[:2500])),
                    "naver_evidence": {"price": pick.get("price"), "rating": pick.get("rating"),
                                       "review_count": pick.get("review_count"),
                                       "purchase_count": pick.get("purchase_count"), "link": pick.get("link")},
                    "aliexpress_evidence": None, "temu_evidence": None,
                    "margin_mode": "resale",
                }
            else:
                asr = _call("aliexpress_search", {"keyword": kw, "limit": 8}, counts)
                aitems = ((asr.get("data") or {}).get("items") or []) if asr.get("ok") else []
                ai = None
                for cand_it in aitems:
                    if cand_it.get("price") and cand_it.get("url"):
                        ai = cand_it
                        break
                if not ai:
                    blocked.append({"keyword": kw, "reason": "no_aliexpress_product"})
                    continue
                ap = _call("aliexpress_product", {"url": ai.get("url")}, counts)
                if ap.get("needs_login"):
                    needs_login.append("aliexpress.com")
                    blocked.append({"keyword": kw, "reason": "aliexpress_login"})
                    continue
                ad = (ap.get("data") or {}) if ap.get("ok") else {}
                ap_price = ad.get("price")
                if not isinstance(ap_price, (int, float)) or ap_price <= 0:
                    blocked.append({"keyword": kw, "reason": "no_cost"})
                    continue
                ship = ad.get("shipping") if isinstance(ad.get("shipping"), (int, float)) else 0
                cost = int(math.ceil(ap_price + (ship if ship and ship < 200000 else 0)))
                tm = _call("temu_search", {"keyword": kw, "limit": 5}, counts)
                titems = ((tm.get("data") or {}).get("items") or []) if tm.get("ok") else []
                temu_ev = None
                if titems:
                    t0 = titems[0]
                    temu_ev = {"price": t0.get("price"), "sales_text": t0.get("sales_text"),
                               "rating": t0.get("rating"), "title": str(t0.get("title") or "")[:80]}
                a_title = re.sub(r"\s*[-|]\s*AliExpress.*$", "", str(ad.get("title") or ai.get("title") or "")).strip()
                _resale_hit = resale_exclude_match(a_title)
                if _resale_hit:
                    blocked.append({"keyword": kw, "title": a_title, "reason": "resale_excluded:" + _resale_hit})
                    continue
                product = {
                    "source": "aliexpress", "keyword": kw, "title": _norm_ws(a_title),
                    "cost": cost, "margin_mode": "affiliate",
                    "wholesale": {"source": "aliexpress", "price": ap_price, "currency": ad.get("currency") or "KRW",
                                  "shipping": ship, "shipping_text": ad.get("shipping_text") or "",
                                  "price_krw": cost, "url": ai.get("url")},
                    "image_urls": list(ad.get("images") or [])[:10],
                    "detail_text": (str(ad.get("specs_text") or "")[:1800] + "\n상품명: " + a_title),
                    "naver_evidence": None,
                    "aliexpress_evidence": {"sales_text": ai.get("sales_text"), "sales_count": ai.get("sales_count"),
                                            "rating": ai.get("rating"), "review_count": ai.get("review_count"),
                                            "price": ai.get("price"), "url": ai.get("url")},
                    "temu_evidence": temu_ev,
                }
                if not ad.get("images"):
                    blocked.append({"keyword": kw, "title": product["title"], "reason": "images_insufficient"})
                    continue

            title_slug = re.sub(r"[^a-z0-9]+", "-", (product.get("title") or "").lower()).strip("-")
            if len(title_slug) >= 3:
                slug = ("comma-" if ch == "comma" else "commafinds-") + title_slug[:40]
            else:
                slug = "item-" + time.strftime("%m%d-%H%M%S") + "-" + str(len(saved))
            slug = slug[:60].rstrip("-")
            saved_images = _download_images(slug, product.get("image_urls") or [])
            if len(saved_images) < 2:
                blocked.append({"keyword": kw, "title": product.get("title"), "reason": "images_insufficient"})
                continue

            prompt = (
                "상품 정보에서 아래 JSON 객체 하나만 작성하라. 적힌 사실만 쓰고, 근거가 없는 값은 지어내지 말고 빈 문자열·빈 배열로 둔다. "
                "specs 3개 이상은 규격·소재·사이즈·중량·용량·전원 등 실제 상세 스펙만 쓰고(상품명·가격·평점·리뷰·구매·배송비 같은 요약 줄 복사 금지), "
                "origin 은 실제 원산지(국가/지역), shipping_days 는 실제 배송 소요일/도착 예정일(숫자 포함), cautions 는 실제 주의사항·단점 2개 이상. "
                "'확인 필요'·'AI에 의해 생성'·'해당사항 없음' 같은 빈칸·면책 문구는 절대 쓰지 마라.\n"
                "{\n"
                '  "title": "제품명(60자 이내)",\n'
                '  "subtitle": "한 줄 설명",\n'
                '  "category": "품목 카테고리 한 단어(뷰티, 반려동물, 캠핑, 차량, 주방, 생활, 패션, 식품 등)",\n'
                '  "specs": ["스펙1", "스펙2", "스펙3"],\n'
                '  "selling_points": ["장점1", "장점2", "장점3"],\n'
                '  "cautions": ["주의1", "주의2"],\n'
                '  "origin": "원산지",\n'
                '  "shipping_days": "배송기간",\n'
                '  "shipping_fee": 0,\n'
                '  "affiliate_url": "https://...",\n'
                '  "affiliate_platform": "aliexpress 또는 other"\n'
                "}\n"
                "상품명: " + str(product.get("title") or "") + "\n키워드: " + kw + "\n근거: " + str(product.get("detail_text") or "")[:2500]
            )
            draft = None
            for _try in range(2):
                try:
                    draft = _draft_from_text("너는 Lab Studio 쇼핑 소싱 담당 모아다. 적힌 사실만 쓰고 추정·지어내기를 금지한다.", prompt)
                    break
                except Exception:
                    draft = None
            if draft is None:
                blocked.append({"keyword": kw, "title": product.get("title"), "reason": "draft_failed"})
                continue
            if not isinstance(draft, dict):
                blocked.append({"keyword": kw, "title": product.get("title"), "reason": "draft_failed"})
                continue
            # 2026-12-22 SH-4: '확인 필요'·'중국' 자동 폴백 삭제 — 근거 없는 값은 빈 값 유지(검증에서 불합격)
            if (not isinstance(draft.get("specs"), list) or len([x for x in draft.get("specs") if str(x).strip()]) < 3 or
                    len([x for x in (draft.get("selling_points") or []) if str(x).strip()]) < 3 or
                    len([x for x in (draft.get("cautions") or []) if str(x).strip()]) < 2):
                blocked.append({"keyword": kw, "title": product.get("title"), "reason": "incomplete_draft"})
                continue

            cat_text = " ".join([str(product.get("title") or ""), str(draft.get("title") or ""), kw,
                                 " ".join(str(x) for x in (draft.get("specs") or []))])
            if bool(_cfg("SOURCING_CATEGORY_FREE", False)):
                category = (str(draft.get("category") or "").strip() or classify_category(ch, cat_text)
                            or kw_cat or "기타")[:40]
            else:
                category = (normalize_sourcing_category(ch, str(draft.get("category") or ""))
                            or classify_category(ch, cat_text) or normalize_sourcing_category(ch, kw_cat))
            if not category:
                blocked.append({"keyword": kw, "title": product.get("title"), "reason": "category_missing"})
                continue

            cost = int(product.get("cost") or 0)
            is_affiliate = product.get("margin_mode") == "affiliate"
            if is_affiliate:
                price = cost
            else:
                price = max(cost + 100, int(math.ceil(cost * 1.5 / 100.0)) * 100)
            fee = draft.get("shipping_fee")
            try:
                shipping_fee = int(fee) if fee not in (None, "") else int(product.get("shipping_fee") or 0)
            except (TypeError, ValueError):
                shipping_fee = int(product.get("shipping_fee") or 0)
            a_url = str(draft.get("affiliate_url") or "").strip()
            if (not a_url.startswith("http") or len(a_url) < 14 or a_url.rstrip(".") in ("https://", "http://")
                    or a_url in ("https://…", "https://...")):
                a_url = str(product.get("link") or (product.get("wholesale") or {}).get("url") or "")

            payload = {
                "channel": ch, "category": category, "slug": slug,
                "emoji": "", "badge": "",
                "title": str(draft.get("title") or product.get("title") or "")[:240],
                "subtitle": str(draft.get("subtitle") or ""),
                "price": price, "original_price": price, "cost": cost,
                "shipping_fee": shipping_fee,
                "shipping_days": str(draft.get("shipping_days") or ""),
                "origin": str(draft.get("origin") or ""),
                "specs": draft.get("specs") or [],
                "selling_points": draft.get("selling_points") or [],
                "cautions": draft.get("cautions") or [],
                "images": saved_images,
                "affiliate_url": a_url,
                "affiliate_platform": (draft.get("affiliate_platform")
                                       if draft.get("affiliate_platform") in ("coupang", "aliexpress", "other")
                                       else ("aliexpress" if ch == "commafinds" else "other")),
                "sort_order": 0,
                "margin_mode": ("affiliate" if is_affiliate else "resale"),
                "source": "moa",
                "sourcing_evidence": {
                    "detail_keyword": kw,
                    "source_category": kw_cat,
                    "itemscout": {"keyword": kw, "grade": m.get("grade"), "search_count": m.get("search_count"),
                                  "product_count": m.get("product_count"), "competition": m.get("competition"),
                                  "grade_fallback": m.get("grade_fallback")},
                    "naver": product.get("naver_evidence"),
                    "aliexpress": product.get("aliexpress_evidence"),
                    "temu": product.get("temu_evidence"),
                    "trend": next(({"period": t.get("period"), "basis_at": t.get("basis_at"), "rank": t.get("rank")}
                                   for t in (collected.get("trend") or []) if t.get("keyword") == kw), None),
                    "wholesale": product.get("wholesale"),
                    "checked_at": datetime.now(KST).isoformat(),
                    "task_id": task_id, "model": SOURCING_MODEL,
                },
            }
            from mw_sourcing_store import upsert_commerce_product
            r = upsert_commerce_product(db, payload, repo_root=ROOT)
            if r.get("ok"):
                saved.append({"channel": ch, "slug": slug, "title": payload["title"], "cost": cost, "price": price,
                              "images": len(saved_images), "category": category, "keyword": kw,
                              "grade": m.get("grade"), "search_count": m.get("search_count"),
                              "competition": m.get("competition"), "source": product.get("source")})
            else:
                blocked.append({"keyword": kw, "title": product.get("title"),
                                "reason": "upsert_failed: " + ",".join(r.get("missing") or [])})

    if (saved and (req.get("source") == "pre-source-2100" or "[소싱 보완]" in title)):
        try:
            from mw_routine_handlers import handle_pre_source
            now = datetime.now(KST)
            rr = handle_pre_source({"db": db, "now": now, "run_date": now.date()})
            pre_source_rerun = {"status": rr.get("status"), "note": rr.get("note")}
        except Exception as e:
            pre_source_rerun = {"error": str(e)[:200]}

    from mw_messages import insert_reply, touch_agent
    from mw_task_report import set_task_status_event

    body = (
        f"[모아 소싱 보고] #{task_id[:8]} {title}\n\n"
        f"■ 저장 {len(saved)}건 — " +
        (" / ".join(
            f"{s['channel']}·{s['slug']} · {s['title'][:40]} · 원가 {s['cost']} / 판매 {s['price']} · {s['images']}컷 · {s.get('keyword')} ({s.get('grade') or '등급?'} {s.get('search_count')})"
            for s in saved) or "없음") +
        "\n■ 기각/막힘: " + json.dumps(blocked[:8], ensure_ascii=False) +
        ("\n■ 로그인 필요: " + ", ".join(sorted(set(needs_login))) if needs_login else "") +
        "\n■ 수집: " + " | ".join(notes[:6]) +
        "\n```json\n" + json.dumps(saved, ensure_ascii=False) + "\n```"
    )
    insert_reply(db, "moa", body, task_id)

    details = {
        "mode": "sourcing_agent",
        "saved": saved,
        "blocked": blocked,
        "needs_login": sorted(set(needs_login)),
        "pre_source_rerun": pre_source_rerun,
    }
    status = "completed" if saved else "on_hold"
    set_task_status_event(db, task_id, status, details, "moa")
    touch_agent(db, "moa", "idle", f"소싱 완료 — 저장 {len(saved)}건")
    return None

def generate_keywords(channel: str, categories: list | tuple | None = None) -> list[str]:
    """채널 카테고리(설정값) 기반 키워드 생성 — 카테고리가 바뀌면 다음 소싱부터 바로 새 카테고리로."""
    cats = [str(c) for c in (categories or []) if str(c).strip()] or list(sourcing_categories(channel) or ())
    system = "너는 Lab Studio 쇼핑 소싱 담당 모아다."
    blocked = sorted({b for c in cats for b in SOURCING_CATEGORY_BLOCK.get(c, ())})[:12]
    prompt = (
        "채널 고정 카테고리: " + (", ".join(cats) if cats else "쇼핑 실용템") + " 만"
        + (" (제외 단어: " + ", ".join(blocked) + ")" if blocked else "")
        + ". 한국어 소싱 키워드 5~8개를 JSON 배열로만 답하라. 위 카테고리에 맞는 상품만 골라라."
    )
    try:
        response = call_gemini(SOURCING_MODEL, system, prompt)
        match = re.search(r'\[.*?\]', response)
        if match:
            keywords = json.loads(match.group())
            if isinstance(keywords, list):
                filtered = [kw for kw in keywords if category_ok(channel, kw) and not resale_exclude_match(kw)][:8]
                if filtered:
                    return filtered
    except Exception as e:  # noqa: BLE001
        log("warn", f"Keyword generation failed: {str(e)[:200]}")
    if cats:
        return list(cats)[:8]
    return DEFAULT_KEYWORDS.get(channel, [])
