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

from mw_channel_config import SOURCING_CATEGORY_KEYWORDS, SOURCING_CATEGORY_BLOCK, sourcing_categories, normalize_sourcing_category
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
    cat_filter = (" and cp.category in (" + ", ".join(lit(c) for c in cats) + ")") if cats else ""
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


def _derive_keywords(ch, cats, titles, trend_keywords, limit=8):
    """수집한 실제 상품명·트렌드 키워드에서 '특징+품목' 세부 키워드를 뽑는다(무료 Gemini 1회 → 규칙 폴백)."""
    blocked = sorted({b for c in cats for b in SOURCING_CATEGORY_BLOCK.get(c, ())})[:15]
    sample_titles = [str(t)[:80] for t in titles[:30] if str(t).strip()]
    sample_trend = list(dict.fromkeys([str(k) for k in trend_keywords if str(k).strip()]))[:20]
    prompt = (
        "아래는 오늘 네이버 쇼핑 인기 상품명과 트렌드 검색어다. 이 안에 실제로 나오는 '특징+품목' 형태의 한국어 세부 검색어를 "
        + str(limit) + "개 뽑아 JSON 배열로만 답하라.\n"
        "규칙: ① 2단어 이상(가능하면 3어절), ② 대분류 이름(" + ", ".join(cats) + ") 그대로 금지, "
        "③ 브랜드명 단독 금지, ④ 상품명에 없는 단어 창작 금지"
        + (" ⑤ 제외 단어: " + ", ".join(blocked) if blocked else "") + ".\n"
        "상품명:\n- " + "\n- ".join(sample_titles) + "\n트렌드 검색어: " + ", ".join(sample_trend)
    )
    try:
        text = call_gemini(SOURCING_MODEL, "너는 Lab Studio 쇼핑 소싱 담당 모아다.", prompt)
        m = re.search(r"\[.*?\]", text or "", re.S)
        if m:
            arr = json.loads(m.group())
            if isinstance(arr, list):
                kws = [_norm_ws(x) for x in arr if isinstance(x, str) and _norm_ws(x)]
                kws = [k for k in kws if len(k.split()) >= 2]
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


def _build_detail_keywords(ch, cats, collected, limit=SOURCING_KEYWORD_MAX):
    """대분류 문자열을 제외한 2단어 이상 세부 키워드 후보 목록(중복 제거)."""
    out = []
    free_mode = bool(_cfg("SOURCING_CATEGORY_FREE", False))
    cat_names = set()
    for c in cats:
        c0 = _norm_ws(c)
        cat_names.update({c0, c0.replace("/", " "), c0.replace("/", "")})
    raw = [t.get("keyword") for t in (collected.get("trend") or [])]
    raw.extend(_derive_keywords(ch, cats, collected.get("titles") or [],
                                [t.get("keyword") for t in (collected.get("trend") or [])], 8))
    for kw in raw:
        k = _norm_ws(kw)
        if not k or k in out or "/" in k or k in cat_names:
            continue
        if len(k.split()) < 2:
            continue
        if not free_mode and not category_ok(ch, k):
            continue
        out.append(k)
        if len(out) >= limit:
            break
    return out


def _download_images(slug, urls):
    """이미지 내려받기 — 4KB~1.5MB, jpg/png/webp 매직 통과분만 hub-img/에 저장(최대 4장)."""
    saved_images = []
    img_dir = os.path.join(ROOT, "hub-img")
    os.makedirs(img_dir, exist_ok=True)
    seen = set()
    for url in urls:
        if len(saved_images) >= 4:
            break
        u = str(url or "").strip()
        if not u.startswith("http") or u in seen:
            continue
        seen.add(u)
        try:
            img_req = urllib.request.Request(u, headers={"User-Agent": "lab-studio-sourcing/1.0"})
            with urllib.request.urlopen(img_req, timeout=8) as res:
                img_data = res.read()
            if not (4000 <= len(img_data) <= 1500000):
                continue
            magic = img_data[:4]
            if magic.startswith(b"\xff\xd8") or magic.startswith(b"\x89PNG") or magic.startswith(b"RIFF"):
                rel = "hub-img/%s-%d.jpg" % (slug, len(saved_images) + 1)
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
        if score > best_score:
            best, best_score = it, score
    return best


def _domeggook_cost(kw, counts):
    """도매꾹 비로그인 검색으로 세부 키워드와 제목이 겹치는 최저 도매가(원가)를 찾는다."""
    dg = _call("domeggook_search", {"keyword": kw}, counts)
    rows = dg.get("data") if isinstance(dg.get("data"), list) else []
    ktoks = {w for w in re.findall(r"[가-힣A-Za-z0-9]+", kw) if len(w) >= 2}
    best = None
    for item in rows:
        title = str(item.get("title") or "")
        price = item.get("price_krw")
        if not isinstance(price, (int, float)) or price <= 0:
            continue
        itoks = {w for w in re.findall(r"[가-힣A-Za-z0-9]+", title) if len(w) >= 2}
        overlap = len(ktoks & itoks)
        if overlap <= 0:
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
    site_caps = {"naver": 14, "itemscout": 18, "1688": 2, "domeggook": 8, "aliexpress": 12, "temu": 6}
    site = site_map.get(tool)  # None for tools not in site_map
    
    if counts["total"] >= 55 or (site and counts.get(site, 0) >= site_caps.get(site, 0)):
        return {"ok": False, "error": "tool_cap"}

    counts["total"] += 1
    if site:
        counts[site] = counts.get(site, 0) + 1
    return browser_tool(tool, params)

def run_sourcing_task(db, task, agent_key="moa") -> dict:
    """소싱 태스크 실행 파이프라인 (1~3단계) - 키워드·네이버·아이템스카우트·원가."""
    task_id = str(task.get("id") or "")
    title = (task.get("title") or "").strip()
    req = parse_request(task)
    channels = [c for c in (req.get("channel") or []) if c in ("comma","commafinds")] or ["comma"]
    need = max(1, int(req.get("need") or 2))
    
    counts = {"total": 0, "naver": 0, "itemscout": 0, "1688": 0, "domeggook": 0, "aliexpress": 0}
    blocked = []
    needs_login = []
    notes = []
    candidates = []
    saved = []
    
    # 1) 키워드 생성
    keywords = {}
    for ch in channels:
        ch_keywords = [kw for kw in generate_keywords(ch, categories_from_settings(db).get(ch)) if category_ok(ch, kw)]
        keywords[ch] = ch_keywords[:8] or DEFAULT_KEYWORDS.get(ch, [])
    
    # 2) 네이버 트렌딩 (채널당 1회 호출)
    for ch in channels:
        nav = _call("naver_trending", {"limit": 30}, counts)
        nav_data = nav.get("data") if isinstance(nav.get("data"), list) else []
        
        for kw in keywords[ch]:
            # 카드 필터링 - 제목에 키워드 포함(2자 이상)
            matched_cards = [
                card for card in nav_data
                if len(kw) >= 2 and kw in card.get("title", "")
            ][:8]
            
            if matched_cards:
                candidates.extend({
                    "channel": ch,
                    "keyword": kw,
                    "title": card.get("title"),
                    "url": card.get("url"),
                    "image_url": card.get("image_url"),
                    "price": card.get("price"),
                    "naver": {
                        "rank": card.get("rank"),
                        "url": card.get("url"),
                        "title": card.get("title"),
                        "price": card.get("price")
                    }
                } for card in matched_cards)
                continue
        
            # 네이버 데이터 없거나 매칭 카드 0건
            notes.append("naver_text")
            candidates.append({
                "channel": ch,
                "keyword": kw,
                "title": kw,
                "url": "",
                "image_url": None
            })
    
    # 3) 아이템스카우트 경쟁 강도 체크
    remaining_candidates = []
    for cand in candidates:
        isc = _call("itemscout_keyword", {"keyword": cand["keyword"]}, counts)
        if isc.get("needs_login"):
            needs_login.append("itemscout.io")
            remaining_candidates.append(cand)
            continue
            
        comp = (isc.get("data") or {}).get("competition")
        if comp is not None and comp >= 1.0:
            blocked.append({
                "title": cand["title"],
                "reason": "competition_high"
            })
            continue
            
        cand["itemscout"] = {
            "keyword": cand["keyword"],
            "product_count": isc.get("data", {}).get("product_count"),
            "search_count": isc.get("data", {}).get("search_count"),
            "competition": comp
        }
        remaining_candidates.append(cand)
    
    candidates = remaining_candidates
    
    # 4) 원가 조사
    remaining_candidates = []
    for cand in candidates:
        cost = None
        wholesale = None
        
        # 1688 이미지 검색 시도
        if cand.get("image_url"):
            w = _call("wholesale_1688", {"image_url": cand["image_url"]}, counts)
            if isinstance(w.get("data"), list) and w["data"]:
                price_cny = w["data"][0].get("price_cny_min")
                if isinstance(price_cny, (int, float)):
                    cost = math.ceil(price_cny * 300)  # 1위안=300원 고정
                    wholesale = {
                        "source": "1688",
                        "price_cny": price_cny,
                        "price_krw": cost,
                        "rate": 300,
                        "url": w["data"][0].get("url", "")
                    }
        
        # 도매꾹 검색 시도
        if not cost and cand["title"]:
            d = _call("domeggook_search", {"keyword": cand["title"]}, counts)
            if isinstance(d.get("data"), list) and d["data"]:
                # 제목 토큰 겹치는 첫 항목
                title_tokens = set(cand["title"].lower().split())
                for item in d["data"]:
                    item_title = item.get("title", "").lower()
                    item_tokens = set(item_title.split())
                    if title_tokens & item_tokens and isinstance(item.get("price_krw"), (int, float)):
                        cost = item["price_krw"]
                        wholesale = {
                            "source": "domeggook",
                            "price_krw": cost,
                            "url": item.get("url", "")
                        }
                        break
        
        # Plan B — 알리익스프레스 직구(국내 1688·도매꾹 원가 미확보 후보만)
        fx_info = None
        if not cost and req.get("plan_b_allowed") and cand.get("url"):
            al = _call("aliexpress_product", {"url": cand["url"]}, counts)
            if al.get("needs_login"):
                needs_login.append("aliexpress.com")
            elif al.get("ok") and isinstance(al.get("data"), dict):
                ad = al["data"]
                p_num = ad.get("price")
                if isinstance(p_num, (int, float)) and p_num > 0:
                    cur = str(ad.get("currency") or "USD").upper()
                    ship = ad.get("shipping") if isinstance(ad.get("shipping"), (int, float)) else 0
                    if cur == "KRW":
                        cost = int(math.ceil(p_num + ship))
                    else:
                        fx = fx_rate("USD") or {}
                        usd_krw = float(fx.get("USD_KRW") or 0) or 1380.0
                        rate = float(fx.get("CNY_KRW") or 0) if cur == "CNY" else usd_krw
                        if not rate:
                            rate = usd_krw
                        cost = int(math.ceil((p_num + ship) * rate))
                        fx_info = {"USD_KRW": usd_krw, "currency": cur, "rate": rate,
                                   "fetched_at": fx.get("fetched_at")}
                    cand["wholesale"] = {"source": "aliexpress", "price": p_num, "currency": cur,
                                         "shipping": ship, "price_krw": cost,
                                         "url": ad.get("url") or cand.get("url") or ""}
                    if isinstance(ad.get("images"), list) and ad["images"]:
                        cand["aliexpress_images"] = list(ad["images"])[:5]
                        if not cand.get("image_url"):
                            cand["image_url"] = ad["images"][0]

        if not cost:
            blocked.append({
                "title": cand["title"],
                "reason": "no_cost"
            })
            continue
            
        cand["cost"] = cost
        cand["wholesale"] = wholesale
        remaining_candidates.append(cand)
    
    candidates = remaining_candidates
    
    # ④~⑧ 단계 실행
    saved = []
    pre_source_rerun = None
    
    for cand in candidates:
        if len(saved) >= need:
            break
        # ④ 상세 초안
        detail_url = cand.get("url") or ""
        text = ""
        page_images = []
        if detail_url:
            pg = _call("fetch_page", {"url": detail_url}, counts)
            if pg.get("ok") and pg.get("data"):
                text = (pg["data"].get("text") or "")[:3000]
                page_images = pg["data"].get("images") or []
        
        prompt = f"""상품 페이지에서 다음 형식으로 JSON 객체 하나를 작성하라. 페이지에 없는 값은 빈 문자열, 지어내지 말 것.
{{
  "title": "제품명",
  "subtitle": "한 줄 설명",
  "specs": ["스펙1", "스펙2", "스펙3"],  // 최소 3개
  "selling_points": ["장점1", "장점2", ...],    // 최소 3개
  "cautions": ["주의1", "주의2", ...],          // 최소 2개
  "origin": "원산지",
  "shipping_days": "배송기간",
  "shipping_fee": 0,                           // 숫자
  "affiliate_url": "제휴URL",                  // 쿠팡 URL 금지
  "affiliate_platform": "coupang|aliexpress|other"
}}

상품: {cand["title"]}
키워드: {cand["keyword"]}
URL: {detail_url}
페이지 내용: {text}"""
        
        try:
            draft_text = call_gemini(SOURCING_MODEL, 
                "너는 Lab Studio 쇼핑 소싱 담당 모아다. 페이지에 적힌 사실만 쓴다. 추정·지어내기 금지.", 
                prompt)
            draft = json.loads(draft_text[draft_text.find("{"):draft_text.rfind("}")+1])
        except Exception:
            blocked.append({"title": cand["title"], "reason": "draft_failed"})
            continue
            
        # 필수값 검사
        if (not isinstance(draft.get("specs"), list) or len(draft.get("specs") or []) < 3 or 
            len(draft.get("selling_points") or []) < 3 or 
            len(draft.get("cautions") or []) < 2 or 
            not draft.get("origin") or 
            not draft.get("shipping_days")):
            blocked.append({"title": cand["title"], "reason": "incomplete_draft"})
            continue
            
        # ⑤ 이미지 다운로드
        img_urls = list({u for u in (page_images + ([cand["image_url"]] if cand.get("image_url") else [])
                                     + list(cand.get("aliexpress_images") or [])) if u})
        saved_images = []
        ch = cand["channel"]
        
        # 슬러그 생성
        title_slug = re.sub(r"[^a-z0-9]+", "-", cand["title"].lower()).strip("-")
        if len(title_slug) >= 3:
            slug = ("comma-" if ch == "comma" else "commafinds-") + title_slug[:40]
        else:
            slug = "item-" + time.strftime("%H%M%S") + "-" + str(len(saved))
            
        # 이미지 다운로드
        img_dir = os.path.join(ROOT, "hub-img")
        os.makedirs(img_dir, exist_ok=True)
        
        for i, url in enumerate(img_urls[:5]):
            try:
                img_req = urllib.request.Request(url, headers={"User-Agent": "lab-studio-sourcing/1.0"})
                with urllib.request.urlopen(img_req, timeout=8) as res:
                    img_data = res.read()
                    if not (4000 <= len(img_data) <= 1500000):
                        continue
                        
                    # 매직 바이트 확인
                    magic = img_data[:4]
                    if (magic.startswith(b"\xff\xd8") or  # jpg
                        magic.startswith(b"\x89PNG") or   # png
                        magic.startswith(b"RIFF")):       # webp
                        img_path = os.path.join(img_dir, f"{slug}-{i+1}.jpg")
                        with open(img_path, "wb") as f:
                            f.write(img_data)
                        saved_images.append(f"hub-img/{slug}-{i+1}.jpg")
            except Exception:
                continue
                
        if len(saved_images) < 2:
            blocked.append({"title": cand["title"], "reason": "images_insufficient"})
            continue
            
        # 카테고리 판별
        cat_text = " ".join(str(x) for x in ([cand.get("title") or "", draft.get("title") or ""] + list(cand.get("keywords") or [])))
        category = normalize_sourcing_category(ch, str(draft.get("category") or "")) or classify_category(ch, cat_text)
        if not category:
            blocked.append({
                "title": cand["title"], 
                "reason": "category_missing"
            })
            continue
            
        # ⑥ upsert
        cost = cand["cost"]
        is_affiliate = (cand.get("wholesale") or {}).get("source") == "aliexpress"
        if is_affiliate:
            price = cost                      # 직구(제휴)는 원가=판매가 허용 — margin_mode='affiliate'
        else:
            price = max(cost + 100, int(math.ceil(cost * 1.5 / 100.0)) * 100)
        payload = {
            "channel": ch,
            "category": category,
            "slug": slug,
            "emoji": "",
            "badge": "",
            "title": str(draft.get("title") or cand["title"])[:240],
            "subtitle": str(draft.get("subtitle") or ""),
            "price": price,
            "original_price": price,
            "cost": cost,
            "shipping_fee": int(draft.get("shipping_fee") or 0),
            "shipping_days": str(draft.get("shipping_days") or ""),
            "origin": str(draft.get("origin") or ""),
            "specs": draft.get("specs") if isinstance(draft.get("specs"), list) else [],
            "selling_points": draft.get("selling_points") or [],
            "cautions": draft.get("cautions") or [],
            "images": saved_images,
            "affiliate_url": str(draft.get("affiliate_url") or detail_url),
            "affiliate_platform": draft.get("affiliate_platform") 
                if draft.get("affiliate_platform") in ("coupang","aliexpress","other") 
                else "other",
            "sort_order": 0,
            "margin_mode": ("affiliate" if is_affiliate else "resale"),
            "source": "moa",
            "sourcing_evidence": {
                "steps": {
                    "naver": cand.get("naver"),
                    "itemscout": cand.get("itemscout"),
                    "wholesale": cand.get("wholesale")
                },
                "checked_at": datetime.now(KST).isoformat(),
                "task_id": task_id,
                "model": SOURCING_MODEL,
                "fx": fx_info
            }
        }
        
        from mw_sourcing_store import upsert_commerce_product
        r = upsert_commerce_product(db, payload, repo_root=ROOT)
        if r.get("ok"):
            saved.append({
                "slug": slug,
                "title": payload["title"],
                "cost": cost,
                "price": price,
                "images": len(saved_images),
                "category": category
            })
        else:
            blocked.append({
                "title": cand["title"], 
                "reason": "upsert_failed: " + ",".join(r.get("missing") or [])
            })
    
    # ⑦ 후속 처리
    if (saved and 
        (req.get("source") == "pre-source-2100" or "[소싱 보완]" in title)):
        try:
            from mw_routine_handlers import handle_pre_source
            now = datetime.now(KST)
            rr = handle_pre_source({"db": db, "now": now, "run_date": now.date()})
            pre_source_rerun = {"status": rr.get("status"), "note": rr.get("note")}
        except Exception as e:
            pre_source_rerun = {"error": str(e)[:200]}
    
    # ⑧ 보고·상태
    from mw_messages import insert_reply, touch_agent
    from mw_task_report import set_task_status_event
    
    body = (
        f"[모아 소싱 보고] #{task_id[:8]} {title}\n\n"
        f"■ 저장 {len(saved)}건 — " + 
        (" / ".join(
            f"{s['slug']} · {s['title'][:40]} · {s['cost']}/{s['price']} · {s['images']}컷" 
            for s in saved) or "없음") + 
        "\n■ 기각/막힘: " + json.dumps(blocked[:6], ensure_ascii=False) + 
        ("\n■ 로그인 필요: " + ", ".join(sorted(set(needs_login))) if needs_login else "") + 
        "\n```json\n" + json.dumps(saved, ensure_ascii=False) + "\n```"
    )
    insert_reply(db, "moa", body, task_id)
    
    details = {
        "mode": "sourcing_agent",
        "saved": saved,
        "blocked": blocked,
        "needs_login": sorted(set(needs_login)),
        "pre_source_rerun": pre_source_rerun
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
                filtered = [kw for kw in keywords if category_ok(channel, kw)][:8]
                if filtered:
                    return filtered
    except Exception as e:  # noqa: BLE001
        log("warn", f"Keyword generation failed: {str(e)[:200]}")
    if cats:
        return list(cats)[:8]
    return DEFAULT_KEYWORDS.get(channel, [])
