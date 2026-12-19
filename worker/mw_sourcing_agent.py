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

# 카테고리 필터 상수
COMMAFINDS_ALLOW = ("캠핑","아웃도어","낚시","백패킹","등산","차박","차량","자동차","바이크","오토바이","자전거","트렁크","커버","햇빛","선글라스","거치대","수납","가방","테이블","의자","매트","텐트","타프","랜턴","스토브","버너","쿨러","아이스박스","헬멧","장갑","미러","핸들","시트","송풍구","훅","걸이","행거")
COMMAFINDS_BLOCK = ("화장품","뷰티","크림","세럼","로션","마스카라","립","충전","led","무선","배터리","usb","전기","콘센트","플러그","주방","조리","냄비","프라이팬","식기","청소","세제","욕실","문구","공구","조명","전구","반려","강아지","고양이","스마트홈","육아","아동","패션","의류","신발")
COMMA_ALLOW = ("뷰티","화장품","올리브영","스킨","에센스","세럼","크림","토너","립","마스크","클렌징","선크림","쿠션","블러셔","향수","샴푸","헤어","네일","반려견","반려동물","강아지","애견","펫","개껌","리드줄","하네스","배변","사료","간식")
COMMA_BLOCK = ("충전","led","무선","배터리","usb","전기","콘센트","플러그")
DEFAULT_KEYWORDS = {
    "commafinds": ["캠핑 장비", "낚시 용품", "백패킹 소품", "차량 용품", "바이크 용품"],
    "comma": ["올리브영 뷰티", "반려견 용품"]
}

def category_ok(channel: str, text: str) -> bool:
    """채널별 카테고리 필터링."""
    text = (text or "").lower()
    if channel == "commafinds":
        if any(b in text for b in COMMAFINDS_BLOCK):
            return False
        return any(a in text for a in COMMAFINDS_ALLOW)
    elif channel == "comma":
        if any(b in text for b in COMMA_BLOCK):
            return False
        return any(a in text for a in COMMA_ALLOW)
    return False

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

def _call(tool: str, params: dict, counts: dict) -> dict:
    """도구 호출 상한 헬퍼 - counts["total"] >= 30 이거나 사이트별 카운트 >= 6 이면 차단."""
    site_map = {
        "naver_trending": "naver",
        "itemscout_keyword": "itemscout", 
        "wholesale_1688": "1688",
        "domeggook_search": "domeggook",
        "aliexpress_product": "aliexpress"
    }
    site = site_map.get(tool)  # None for tools not in site_map
    
    if counts["total"] >= 30 or (site and counts.get(site, 0) >= 6):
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
    
    # 1) 키워드 생성
    keywords = {}
    for ch in channels:
        ch_keywords = [kw for kw in generate_keywords(ch) if category_ok(ch, kw)]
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
    
    return {
        "candidates": candidates,
        "blocked": blocked,
        "needs_login": needs_login,
        "counts": counts,
        "notes": notes,
        "channels": channels,
        "need": need,
        "task_id": task_id,
        "req": req,
        "title": title
    }

def generate_keywords(channel: str) -> list[str]:
    """채널별 키워드 생성."""
    system = "너는 Lab Studio 쇼핑 소싱 담당 모아다."
    if channel == "commafinds":
        prompt = (
            "채널 고정 카테고리: 직구(쉼표 직구템) — 캠핑/아웃도어, 차량/바이크 만"
            "(비전자·KC 비대상, 충전·LED·무선·배터리 단어 제외). "
            "한국어 키워드 5~8개를 JSON 배열로만 답하라."
        )
    elif channel == "comma":
        prompt = (
            "채널 고정 카테고리: 국내(쉼표의자리) — 뷰티/화장품(올리브영 기준), "
            "반려견/반려동물 만. 한국어 키워드 5~8개를 JSON 배열로만 답하라."
        )
    
    try:
        response = call_gemini(SOURCING_MODEL, system, prompt)
        # JSON 배열 추출
        match = re.search(r'\[.*?\]', response)
        if match:
            keywords = json.loads(match.group())
            if isinstance(keywords, list):
                # 카테고리 필터링 후 최대 8개 반환
                filtered = [kw for kw in keywords if category_ok(channel, kw)][:8]
                if filtered:
                    return filtered
    except Exception as e:
        log("warn", f"Keyword generation failed: {str(e)[:200]}")
    
    return DEFAULT_KEYWORDS.get(channel, [])
