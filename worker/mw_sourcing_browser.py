# -*- coding: utf-8 -*-
"""mw_sourcing_browser.py — 모아 직접 소싱 브라우저 골격·가드·fetch_page·CLI (2/3-A)."""
import argparse
import json
import os
import re
import sys
import time
import urllib.parse

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from playwright.sync_api import sync_playwright
import psutil

PROFILE_DIR = os.environ.get("LAB_SOURCING_PROFILE_DIR") or r"D:\LabStudio\chrome-sourcing-profile"
MIN_AVAIL_MB = int(os.environ.get("LAB_SOURCING_MIN_AVAIL_MB", "350"))
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sourcing_browser.log")
FORBIDDEN_DOMAINS = ("coupang.com", "paypal.com")
FORBIDDEN_PATH_PARTS = ("/login", "/signin", "/checkout", "/order", "/cart", "/payment", "/pay")

# Naver Shopping trending selectors
NAVER_CARD_SELECTOR = "a[href*='shopping.naver.com'], a[href*='search.shopping.naver.com']"
NAVER_IMAGE_SELECTOR = "img"
NAVER_PRICE_REGEX = r"[0-9,]+"

# ItemScout keyword regex patterns
ITEMSCOUT_PRODUCT_REGEX = r"상품\s*수[^0-9]{0,20}([0-9,]+)" 
ITEMSCOUT_SEARCH_REGEX = r"검색\s*수[^0-9]{0,20}([0-9,]+)"
ITEMSCOUT_LOGIN_PHRASES = ("로그인이 필요", "로그인 후")

NAVER_SHOPPING_URL = "https://search.naver.com/search.naver?where=shopping&query={kw}"
NAVER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def _http_get(url, timeout=25):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": NAVER_UA, "Accept-Language": "ko-KR,ko;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return res.status, res.read().decode("utf-8", "replace")


def _to_int(text):
    """1,234 / 2.1만 / 1천+ / 5K+ → 정수 (해석 불가면 None)."""
    s = str(text or "").strip().replace(",", "").replace("+", "")
    if not s:
        return None
    m = re.match(r"([0-9]+(?:\.[0-9]+)?)\s*(만|천|K|k|M|m)?", s)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2)
    if unit == "만":
        num *= 10000
    elif unit == "천":
        num *= 1000
    elif unit in ("K", "k"):
        num *= 1000
    elif unit in ("M", "m"):
        num *= 1000000
    return int(num)


def naver_datalab_keywords(ctx, params, deadline):
    """네이버 데이터랩 쇼핑인사이트 — 분야별 인기검색어 상위 20 (일반 HTTP POST)."""
    import datetime as _dt
    import urllib.request
    cid = str((params or {}).get("cid") or "").strip()
    if not cid:
        return {"ok": False, "data": None, "error": "missing_cid", "needs_login": False, "_n": 0}
    end = _dt.date.today()
    start = end - _dt.timedelta(days=29)
    body = urllib.parse.urlencode({
        "cid": cid, "startDate": start.isoformat(), "endDate": end.isoformat(),
        "timeUnit": "date", "gender": "", "device": "", "age": "",
    }).encode()
    req = urllib.request.Request(
        "https://datalab.naver.com/shoppingInsight/getCategoryKeywordRank.naver",
        data=body, method="POST",
        headers={"User-Agent": NAVER_UA,
                 "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                 "Referer": "https://datalab.naver.com/shoppingInsight/sCategory.naver"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            obj = json.loads(res.read().decode("utf-8", "replace"))
        ranks = obj.get("ranks") or []
        kws = []
        for i, item in enumerate(ranks[:20]):
            kw = str(item.get("keyword") or "").strip()
            if kw:
                kws.append({"rank": i + 1, "keyword": kw})
        return {"ok": True, "data": {"cid": cid, "keywords": kws,
                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S")},
                "error": None, "needs_login": False, "_n": len(kws)}
    except Exception as e:
        return {"ok": False, "data": None, "error": ("datalab_error: " + str(e)[:200]),
                "needs_login": False, "_n": 0}


def naver_shopping_search(ctx, params, deadline):
    """네이버 검색 쇼핑탭 HTML 파싱 — 상품명·가격·배송비·평점·리뷰수·구매수·링크 (일반 HTTP GET)."""
    import html as _html
    kw = str((params or {}).get("keyword") or "").strip()
    limit = int((params or {}).get("limit") or 20)
    if not kw:
        return {"ok": False, "data": None, "error": "missing_keyword", "needs_login": False, "_n": 0}
    url = NAVER_SHOPPING_URL.replace("{kw}", urllib.parse.quote(kw))
    try:
        st, page_html = _http_get(url)
    except Exception as e:
        return {"ok": False, "data": None, "error": ("naver_shopping_error: " + str(e)[:200]),
                "needs_login": False, "_n": 0}
    items = []
    for block in page_html.split('data-slog-content="')[1:]:
        seg = block[:12000]
        m_alt = re.search(r'<img[^>]+alt="([^"]+)"', seg)
        if not m_alt:
            continue
        title = _html.unescape(re.sub(r"<[^>]+>", "", m_alt.group(1))).strip()
        txt = _html.unescape(re.sub(r"<[^>]+>", " ", seg))
        txt = re.sub(r"\s+", " ", txt)
        core = txt.split("포인트 적립")[0]
        prices = [int(x.replace(",", "")) for x in re.findall(r"([0-9][0-9,]{2,8})\s?원", core)]
        if len(title) < 6 or not prices:
            continue
        price = prices[0]
        m_disc = re.search(r"할인\s+([0-9][0-9,]*)\s?원", txt)
        if m_disc:
            price = int(m_disc.group(1).replace(",", ""))
        shipping_fee = None
        m_ship = re.search(r"배송비\s*(무료|[0-9][0-9,]*)\s?원?", txt)
        if m_ship:
            shipping_fee = 0 if m_ship.group(1) == "무료" else int(m_ship.group(1).replace(",", ""))
        rating = None
        review_count = None
        m_rate = re.search(r"([0-9]\.[0-9]{1,2})\s*(?:\(\s*([0-9][0-9,.]*[만천]?)\s*\)|([0-9][0-9,]*[만천]?))", txt)
        if m_rate:
            rating = float(m_rate.group(1))
            review_count = _to_int(m_rate.group(2) or m_rate.group(3))
        purchase_count = None
        m_buy = re.search(r"구매\s*([0-9][0-9,]*[만천]?\+?)", txt)
        if m_buy:
            purchase_count = _to_int(m_buy.group(1))
        m_link = re.search(r'<a[^>]+href="(https?://[^"]+)"', seg)
        link = _html.unescape(m_link.group(1)) if m_link else ""
        m_img = re.search(r'<img[^>]+src="(https?://[^"]+)"', seg)
        image_url = _html.unescape(m_img.group(1)) if m_img else ""
        items.append({"title": title[:200], "price": price, "prices": prices[:6],
                      "shipping_fee": shipping_fee, "rating": rating, "review_count": review_count,
                      "purchase_count": purchase_count, "link": link, "image_url": image_url})
        if len(items) >= limit:
            break
    return {"ok": True, "data": {"keyword": kw, "items": items,
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S")},
            "error": None, "needs_login": False, "_n": len(items)}
PAGE_TIMEOUT_MS = 20000
TOTAL_DEADLINE_S = 60
LOGIN_PATH_PARTS = ("/login", "/signin")


def check_url(url):
    try:
        parsed = urllib.parse.urlparse(url or "")
    except Exception:
        return "bad_url"
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return "bad_url"
    host = parsed.hostname.lower()
    for domain in FORBIDDEN_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return "forbidden_domain"
    path = (parsed.path or "").lower()
    for part in FORBIDDEN_PATH_PARTS:
        if part in path:
            return "forbidden_url"
    return None


def append_log(tool, host, ok, n):
    line = time.strftime("%Y-%m-%d %H:%M:%S") + f" {tool} {host} ok={ok} n={n}\n"
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


def available_mb():
    try:
        return psutil.virtual_memory().available / (1024 * 1024)
    except Exception:
        return None


def _route_handler(route, request):
    try:
        if request.method == "GET":
            route.continue_()
            return
        # itemscout.io(api 포함) 로그인 확인·키워드 조회용 읽기 POST만 허용, 광고·트래킹·쓰기는 차단
        host = (urllib.parse.urlparse(request.url).hostname or "").lower()
        if host == "itemscout.io" or host.endswith(".itemscout.io"):
            route.continue_()
        else:
            route.abort()
    except Exception:
        try:
            route.continue_()
        except Exception:
            pass


def open_context(p):
    if os.path.isdir(PROFILE_DIR):
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=PROFILE_DIR,
            channel="chrome",
            headless=True,
            locale="ko-KR",
            viewport={"width": 1280, "height": 900},
        )
        browser = None
        profile = "persistent"
    else:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(locale="ko-KR", viewport={"width": 1280, "height": 900})
        profile = "none"
    try:
        ctx.route("**/*", _route_handler)
    except Exception:
        pass
    return ctx, browser, profile


def fetch_page(ctx, params, deadline):
    url = (params or {}).get("url", "") or ""
    bad = check_url(url)
    if bad:
        return {"ok": False, "data": None, "error": bad, "needs_login": False, "_n": 0}

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {"ok": False, "data": None, "error": "deadline_exceeded", "needs_login": False, "_n": 0}
    timeout_ms = max(1000, min(PAGE_TIMEOUT_MS, int(remaining * 1000)))

    page = ctx.new_page()
    try:
        page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")

        final_url = page.url or url
        final_bad = check_url(final_url)
        if final_bad:
            final_path = (urllib.parse.urlparse(final_url).path or "").lower()
            if any(part in final_path for part in LOGIN_PATH_PARTS):
                return {"ok": False, "data": None, "error": "needs_login", "needs_login": True, "_n": 0}
            return {"ok": False, "data": None, "error": final_bad, "needs_login": False, "_n": 0}

        try:
            text = page.inner_text("body")[:4000]
        except Exception:
            text = ""
        # Get image URLs - filter HTTP/HTTPS only, remove duplicates, max 30
        images = page.eval_on_selector_all(
            "img",
            "els => els.map(e => (e.currentSrc || e.src || '')).filter(s => s && (s.startsWith('http://') || s.startsWith('https://')))"
        )
        # Remove duplicates while preserving order
        images = list(dict.fromkeys(images))[:30]
        try:
            title = page.title()
        except Exception:
            title = ""
        data = {"url": final_url, "title": title, "text": text, "images": images or []}
        return {"ok": True, "data": data, "error": None, "needs_login": False, "_n": len(data["images"])}
    except Exception as e:
        msg = (str(e) or type(e).__name__).strip().replace("\n", " ")
        error = "timeout" if "Timeout" in type(e).__name__ else msg[:300]
        return {"ok": False, "data": None, "error": error, "needs_login": False, "_n": 0}
    finally:
        try:
            page.close()
        except Exception:
            pass


def temu_search(ctx, params, deadline):
    """테무 검색 결과 파싱 (temu.com/kr/search_result.html?search_key=<키워드>)."""
    kw = str((params or {}).get("keyword") or "").strip()
    limit = int((params or {}).get("limit") or 12)
    if not kw:
        return {"ok": False, "data": None, "error": "missing_keyword", "needs_login": False, "_n": 0}
    url = "https://www.temu.com/kr/search_result.html?search_key=" + urllib.parse.quote(kw)
    bad = check_url(url)
    if bad:
        return {"ok": False, "data": None, "error": bad, "needs_login": False, "_n": 0}
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {"ok": False, "data": None, "error": "deadline_exceeded", "needs_login": False, "_n": 0}
    timeout_ms = max(1000, min(PAGE_TIMEOUT_MS, int(remaining * 1000)))
    page = ctx.new_page()
    try:
        page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
        page.wait_for_timeout(4500)
        raw = page.evaluate("""(limit) => {
            const as = [...document.querySelectorAll('a')].filter(a => /-g-\\d+\\.html/.test(a.href || ''));
            const seen = new Set(); const out = [];
            for (const a of as) {
                const m = a.href.match(/-g-(\\d+)\\.html/);
                const id = m ? m[1] : '';
                if (!id || seen.has(id)) continue;
                const t = (a.innerText || '').replace(/\\s+/g, ' ').trim();
                if (t.length < 8) continue;
                const img = a.querySelector('img');
                seen.add(id);
                out.push({ id: id, text: t.slice(0, 220), url: a.href,
                           image_url: (img && (img.currentSrc || img.src)) || '' });
                if (out.length >= limit) break;
            }
            return out;
        }""", limit)
        parsed = []
        for it in raw or []:
            t = str(it.get("text") or "")
            m_price = re.search(r"([0-9][0-9,]*)\s*원", t)
            m_sales = re.search(r"([0-9][0-9,.]*\s*[KkMm만]?\+?)\s*(?:개\s*)?(?:판매|sold)", t)
            parsed.append({
                "title": t[:200],
                "price": int(m_price.group(1).replace(",", "")) if m_price else None,
                "sales_text": m_sales.group(0)[:24] if m_sales else None,
                "sales_count": _to_int(m_sales.group(1)) if m_sales else None,
                "rating": None, "review_count": None,
                "url": it.get("url"), "image_url": it.get("image_url") or "",
            })
        return {"ok": True, "data": {"keyword": kw, "items": parsed,
                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S")},
                "error": None, "needs_login": False, "_n": len(parsed)}
    except Exception as e:
        msg = (str(e) or type(e).__name__).strip().replace("\n", " ")
        error = "timeout" if "Timeout" in type(e).__name__ else msg[:300]
        return {"ok": False, "data": None, "error": error, "needs_login": False, "_n": 0}
    finally:
        try:
            page.close()
        except Exception:
            pass

def naver_trending(ctx, params, deadline):
    """네이버 쇼핑 트렌딩 상품 추출"""
    url = os.environ.get("LAB_NAVER_TREND_URL") or "https://shopping.naver.com/"
    bad = check_url(url)
    if bad:
        return {"ok": False, "data": None, "error": bad, "needs_login": False, "_n": 0}

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {"ok": False, "data": None, "error": "deadline_exceeded", "needs_login": False, "_n": 0}
    timeout_ms = max(1000, min(PAGE_TIMEOUT_MS, int(remaining * 1000)))

    page = ctx.new_page()
    try:
        page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)

        limit = int(params.get("limit", 30))
        cards = page.eval_on_selector_all(
            NAVER_CARD_SELECTOR,
            """els => els
                .filter(el => {
                    const t = (el.textContent || '').trim();
                    if (t.length < 8 || t.length > 150) return false;
                    if (el.href === 'https://shopping.naver.com/' || el.href === 'https://shopping.naver.com') return false;
                    const hasImg = el.querySelector('img');
                    const hasNumber = /[0-9]{3,}/.test(t);
                    return hasImg || hasNumber;
                })
                .slice(0, %d)
                .map((el, i) => {
                    const img = el.querySelector('img');
                    const priceText = el.textContent.match(/%s/)?.[0];
                    return {
                        rank: i + 1,
                        title: el.textContent.trim(),
                        price: priceText ? parseInt(priceText.replace(/,/g, '')) : null,
                        url: el.href,
                        image_url: img?.src || null
                    };
                })""" % (limit, NAVER_PRICE_REGEX)
        )

        if not cards:
            text = page.inner_text("body")[:1500]
            return {"ok": True, "data": {"parse": "text", "text": text}, "error": None, "needs_login": False, "_n": 0}

        return {"ok": True, "data": cards, "error": None, "needs_login": False, "_n": len(cards)}
    except Exception as e:
        msg = (str(e) or type(e).__name__).strip().replace("\n", " ")
        error = "timeout" if "Timeout" in type(e).__name__ else msg[:300]
        return {"ok": False, "data": None, "error": error, "needs_login": False, "_n": 0}
    finally:
        try:
            page.close()
        except Exception:
            pass

def itemscout_trend(ctx, params, deadline):
    """아이템스카우트 키워드분석 홈 — 일간·주간 트렌드 키워드 표 파싱 (프로필 Playwright)."""
    base_url = "https://itemscout.io/keyword"
    bad = check_url(base_url)
    if bad:
        return {"ok": False, "data": None, "error": bad, "needs_login": False, "_n": 0}
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {"ok": False, "data": None, "error": "deadline_exceeded", "needs_login": False, "_n": 0}
    timeout_ms = max(1000, min(PAGE_TIMEOUT_MS, int(remaining * 1000)))
    page = ctx.new_page()
    try:
        page.goto(base_url, timeout=timeout_ms, wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
        body = page.inner_text("body") or ""
        if any(p in body for p in ITEMSCOUT_LOGIN_PHRASES) or "/login" in (page.url or ""):
            return {"ok": False, "data": None, "error": "needs_login", "needs_login": True, "_n": 0}
        rows = []
        period = None
        basis = ""
        counts_by_period = {"daily": 0, "weekly": 0}
        for raw in body.splitlines():
            s = raw.strip()
            if not s:
                continue
            if "일간 트렌드 키워드" in s:
                period, basis = "daily", ""
                continue
            if "주간 트렌드 키워드" in s:
                period, basis = "weekly", ""
                continue
            if period and "기준" in s and re.search(r"\d{4}-\d{2}-\d{2}", s):
                basis = s.replace("기준", "").strip()
                continue
            if not period or counts_by_period[period] >= 10:
                continue
            parts = [x.strip() for x in raw.split("\t") if x.strip() != ""]
            if parts and not re.search(r"[0-9]", parts[0]):
                parts = parts[1:]
            if len(parts) >= 6 and parts[0].isdigit():
                try:
                    rows.append({"period": period, "basis_at": basis, "rank": int(parts[0]),
                                 "keyword": parts[1], "category": parts[2],
                                 "search_count": int(parts[3].replace(",", "")) if parts[3].replace(",", "").isdigit() else None,
                                 "product_count": int(parts[4].replace(",", "")) if parts[4].replace(",", "").isdigit() else None,
                                 "competition": float(parts[5].replace(",", "")) if re.match(r"^[0-9.]+$", parts[5]) else None})
                    counts_by_period[period] += 1
                except ValueError:
                    continue
        return {"ok": True, "data": {"checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "rows": rows},
                "error": None, "needs_login": False, "_n": len(rows)}
    except Exception as e:
        msg = (str(e) or type(e).__name__).strip().replace("\n", " ")
        error = "timeout" if "Timeout" in type(e).__name__ else msg[:300]
        return {"ok": False, "data": None, "error": error, "needs_login": False, "_n": 0}
    finally:
        try:
            page.close()
        except Exception:
            pass

def itemscout_keyword(ctx, params, deadline):
    """ItemScout 키워드 분석 데이터 추출"""
    kw = params.get("keyword", "")
    if not kw:
        return {"ok": False, "data": None, "error": "missing_keyword", "needs_login": False, "_n": 0}

    base_url = os.environ.get("LAB_ITEMSCOUT_URL") or "https://itemscout.io/keyword"
    url_tmpl = os.environ.get("LAB_ITEMSCOUT_URL_TMPL") or "https://itemscout.io/keyword?keyword={kw}"
    bad = check_url(base_url)
    if bad:
        return {"ok": False, "data": None, "error": bad, "needs_login": False, "_n": 0}

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {"ok": False, "data": None, "error": "deadline_exceeded", "needs_login": False, "_n": 0}
    timeout_ms = max(1000, min(PAGE_TIMEOUT_MS, int(remaining * 1000)))

    page = ctx.new_page()
    try:
        page.goto(base_url, timeout=timeout_ms, wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        # 실제 화면은 /keyword 검색창에 키워드를 넣고 Enter → /keyword/<번호> 결과 페이지로 이동한다
        searched = False
        try:
            box = page.locator("input[placeholder*='검색']").first
            box.fill(kw, timeout=5000)
            box.press("Enter")
            page.wait_for_timeout(3000)
            searched = ("/keyword/" in (page.url or "")) or (kw in page.inner_text("body"))
        except Exception:
            searched = False
        if not searched:
            url = url_tmpl.replace("{kw}", urllib.parse.quote(kw))
            page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)

        # Check if login required
        if "/login" in page.url or "/signin" in page.url:
            return {"ok": False, "data": None, "error": "needs_login", "needs_login": True, "_n": 0}

        body_text = page.inner_text("body")
        if any(phrase in body_text for phrase in ITEMSCOUT_LOGIN_PHRASES):
            return {"ok": False, "data": None, "error": "needs_login", "needs_login": True, "_n": 0}

        # Check for login required
        if "/login" in page.url or "/signin" in page.url or "로그인" in body_text:
            return {"ok": False, "data": None, "error": "needs_login", "needs_login": True, "_n": 0}

        # Extract product and search counts
        # 2026-12-21: '-' 미표시·교차매칭 수정 + 등급 라벨 파싱
        body_flat = re.sub(r"\s+", " ", body_text)
        product_match = re.search(
            r"상품\s*수\s*(?:-\s*개?|([0-9][0-9,]*)\s*개)\s*(?:\d{1,2}/\d{1,2}\s*기준)?\s*한\s*달\s*검색\s*수\s*(?:-\s*회?|([0-9][0-9,]*)\s*회)",
            body_flat)
        search_match = re.search(r"한\s*달\s*검색\s*수\s*(?:-\s*회?|([0-9][0-9,]*)\s*회)", body_flat)
        grade_match = re.search(r"경쟁강도\s*([0-9][0-9.,]*)\s*(최상|좋음|보통|나쁨|아주나쁨)?", body_flat)

        product_count = int(product_match.group(1).replace(",", "")) if (product_match and product_match.group(1)) else None
        search_count = int(search_match.group(1).replace(",", "")) if (search_match and search_match.group(1)) else None
        grade = None
        grade_comp = None
        if grade_match:
            try:
                grade_comp = float(grade_match.group(1).replace(",", ""))
            except ValueError:
                grade_comp = None
            grade = grade_match.group(2) or None

        competition = None
        if grade_comp is not None:
            competition = round(grade_comp, 2)
        elif product_count and search_count and search_count > 0:
            competition = round(product_count / search_count, 2)

        return {
            "ok": True,
            "data": {
                "keyword": kw,
                "product_count": product_count,
                "search_count": search_count,
                "competition": competition,
                "grade": grade,
                "url": page.url,
                "excerpt": body_text[:500]
            },
            "error": None,
            "needs_login": False,
            "_n": 1
        }
    except Exception as e:
        msg = (str(e) or type(e).__name__).strip().replace("\n", " ")
        error = "timeout" if "Timeout" in type(e).__name__ else msg[:300]
        return {"ok": False, "data": None, "error": error, "needs_login": False, "_n": 0}
    finally:
        try:
            page.close()
        except Exception:
            pass

def wholesale_1688(ctx, params, deadline):
    """1688.com wholesale product search by image or keyword"""
    image_url = (params or {}).get("image_url", "")
    keyword = (params or {}).get("keyword", "")
    
    if not image_url and not keyword:
        return {"ok": False, "data": None, "error": "missing_params", "needs_login": False, "_n": 0}
    
    if image_url:
        url = "https://s.1688.com/youyuan/index.htm?tab=imageSearch&imageAddress=" + urllib.parse.quote(image_url, safe="")
    else:
        url = "https://s.1688.com/selloffer/offer_search.htm?keywords=" + urllib.parse.quote(keyword)

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {"ok": False, "data": None, "error": "deadline_exceeded", "needs_login": False, "_n": 0}
    timeout_ms = max(1000, min(PAGE_TIMEOUT_MS, int(remaining * 1000)))

    page = ctx.new_page()
    try:
        page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)

        final_url = page.url or url
        body_text = page.inner_text("body")
        
        # Check for login/captcha wall
        if "/login" in final_url or any(x in body_text for x in ["captcha", "滑块", "验证码", "请登录"]):
            return {"ok": False, "data": None, "error": "blocked", "needs_login": True, "_n": 0}

        # Extract product cards
        cards = page.eval_on_selector_all(
            'a[href*="detail.1688.com"]',
            """els => els.slice(0, 10).map(el => {
                const title = (el.getAttribute('title') || el.textContent || '').trim().slice(0, 100);
                const text = (el.textContent || '').trim();
                
                // Extract price range
                let price_cny_min = null, price_cny_max = null;
                const priceMatch = text.match(/¥\\s*([0-9.]+)(?:\\s*-\\s*([0-9.]+))?/);  # noqa: W605
                if (priceMatch) {
                    price_cny_min = parseFloat(priceMatch[1]);
                    price_cny_max = priceMatch[2] ? parseFloat(priceMatch[2]) : price_cny_min;
                }
                
                // Extract MOQ
                let moq = null;
                const moqMatch = text.match(/([0-9,]+)\s*起批/);
                if (moqMatch) moq = parseInt(moqMatch[1].replace(',', ''));
                
                return {
                    title: title,
                    price_cny_min: price_cny_min,
                    price_cny_max: price_cny_max,
                    moq: moq,
                    url: el.href,
                    image_url: el.querySelector('img')?.src || null
                };
            })"""
        )
        
        if not cards:
            return {"ok": True, "data": {"parse": "text", "text": body_text[:1500]}, "error": None, "needs_login": False, "_n": 0}
            
        return {"ok": True, "data": cards, "error": None, "needs_login": False, "_n": len(cards)}
    except Exception as e:
        msg = (str(e) or type(e).__name__).strip().replace("\n", " ")
        error = "timeout" if "Timeout" in type(e).__name__ else msg[:300]
        return {"ok": False, "data": None, "error": error, "needs_login": False, "_n": 0}
    finally:
        try:
            page.close()
        except Exception:
            pass

def domeggook_search(ctx, params, deadline):
    """Domeggook.com Korean wholesale search"""
    kw = params.get("keyword", "")
    if not kw:
        return {"ok": False, "data": None, "error": "missing_keyword", "needs_login": False, "_n": 0}
    
    try:
        kw_q = urllib.parse.quote(kw.encode("euc-kr"))
    except Exception:
        kw_q = urllib.parse.quote(kw)
    url = (os.environ.get("LAB_DOMEGGOOK_SEARCH_URL") or
           "https://www.domeggook.com/main/item/itemList.php?sw={kw}&sf=ttl").replace("{kw}", kw_q)

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {"ok": False, "data": None, "error": "deadline_exceeded", "needs_login": False, "_n": 0}
    timeout_ms = max(1000, min(PAGE_TIMEOUT_MS, int(remaining * 1000)))

    page = ctx.new_page()
    try:
        page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)

        final_url = page.url or url
        body_text = page.inner_text("body")
        
        # 도매꾹은 비로그인 검색·상세 조회가 가능 — 실제 로그인 폼으로 리다이렉트될 때만 막는다
        if "mem_loginform" in final_url.lower() or "/login" in final_url.lower():
            return {"ok": False, "data": None, "error": "needs_login", "needs_login": True, "_n": 0}

        # Extract product cards — 비로그인 검색결과 목록(li[id] a.title) 우선
        cards = page.eval_on_selector_all(
            "li[id] a.title, li a.title, a.title",
            """els => {
                const pref = [...document.querySelectorAll("li[id] a.title")];
                const use = pref.length ? pref : els;
                const seen = new Set(); const out = [];
                for (const a of use) {
                    const txt = (a.textContent || "").replace(/\\s+/g, " ").trim();
                    const m = (a.href || "").match(/domeggook\\.com\\/(\\d+)/);
                    if (!m || seen.has(m[1]) || txt.length < 4) continue;
                    seen.add(m[1]);
                    const li = a.closest("li");
                    const amt = li ? li.querySelector(".amt b") : null;
                    const pt = amt ? (amt.textContent || "").replace(/[^0-9]/g, "") : "";
                    out.push({ title: txt.slice(0, 150), price_krw: pt ? parseInt(pt, 10) : null,
                               url: "https://www.domeggook.com/" + m[1] });
                    if (out.length >= 10) break;
                }
                return out;
            }"""
        )
        
        if not cards:
            return {"ok": True, "data": {"parse": "text", "text": body_text[:1500]}, "error": None, "needs_login": False, "_n": 0}
            
        return {"ok": True, "data": cards, "error": None, "needs_login": False, "_n": len(cards)}
    except Exception as e:
        msg = (str(e) or type(e).__name__).strip().replace("\n", " ")
        error = "timeout" if "Timeout" in type(e).__name__ else msg[:300]
        return {"ok": False, "data": None, "error": error, "needs_login": False, "_n": 0}
    finally:
        try:
            page.close()
        except Exception:
            pass

def aliexpress_search(ctx, params, deadline):
    """알리익스프레스 검색 결과 파싱 (ko.aliexpress.com/w/wholesale-<키워드>.html)."""
    kw = str((params or {}).get("keyword") or "").strip()
    limit = int((params or {}).get("limit") or 12)
    if not kw:
        return {"ok": False, "data": None, "error": "missing_keyword", "needs_login": False, "_n": 0}
    url = "https://ko.aliexpress.com/w/wholesale-" + urllib.parse.quote(kw) + ".html"
    bad = check_url(url)
    if bad:
        return {"ok": False, "data": None, "error": bad, "needs_login": False, "_n": 0}
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {"ok": False, "data": None, "error": "deadline_exceeded", "needs_login": False, "_n": 0}
    timeout_ms = max(1000, min(PAGE_TIMEOUT_MS, int(remaining * 1000)))
    page = ctx.new_page()
    try:
        page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        raw = page.evaluate("""(limit) => {
            const as = [...document.querySelectorAll('a')].filter(a => /\\/item\\/\\d+/.test(a.href || ''));
            const seen = new Set(); const out = [];
            for (const a of as) {
                const m = a.href.match(/\\/item\\/(\\d+)/);
                const id = m ? m[1] : '';
                if (!id || seen.has(id)) continue;
                const t = (a.innerText || '').replace(/\\s+/g, ' ').trim();
                if (t.length < 10) continue;
                const img = a.querySelector('img');
                seen.add(id);
                out.push({ id: id, text: t.slice(0, 220), url: 'https://ko.aliexpress.com/item/' + id + '.html',
                           image_url: (img && (img.currentSrc || img.src)) || '' });
                if (out.length >= limit) break;
            }
            return out;
        }""", limit)
        parsed = []
        for it in raw or []:
            t = str(it.get("text") or "")
            m_price = re.search(r"₩\s?([0-9][0-9,.]*)", t)
            m_sales = re.search(r"([0-9]+(?:\.[0-9]+)?\s*[KkMm]?\+?)\s*판매", t)
            m_rate = re.search(r"([0-9]\.[0-9])\s*\(\s*([0-9][0-9,.]*)\s*\)", t)
            cut_candidates = [m.start() for m in (m_price, m_sales, m_rate) if m]
            cut = min(cut_candidates) if cut_candidates else len(t)
            parsed.append({
                "title": t[:cut].strip()[:200],
                "price": int(float(m_price.group(1).replace(",", ""))) if m_price else None,
                "sales_text": (m_sales.group(1) + " 판매") if m_sales else None,
                "sales_count": _to_int(m_sales.group(1)) if m_sales else None,
                "rating": float(m_rate.group(1)) if m_rate else None,
                "review_count": _to_int(m_rate.group(2)) if m_rate else None,
                "url": it.get("url"), "image_url": it.get("image_url") or "",
            })
        return {"ok": True, "data": {"keyword": kw, "items": parsed,
                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S")},
                "error": None, "needs_login": False, "_n": len(parsed)}
    except Exception as e:
        msg = (str(e) or type(e).__name__).strip().replace("\n", " ")
        error = "timeout" if "Timeout" in type(e).__name__ else msg[:300]
        return {"ok": False, "data": None, "error": error, "needs_login": False, "_n": 0}
    finally:
        try:
            page.close()
        except Exception:
            pass


# ---------------------------------------------------------------- 2026-12-25 SHP: 알리 판매가 파싱 (원가·미선택 옵션가 오탐 수정)
#  2026-12-25 실측(ko.aliexpress.com):
#   · Ortizan 스피커: 본문 첫 통화가 '원가 ₩67,500'(줄그은 원가) → 매출가 ₩32,400 대신 67,500 을 읽어 탈락.
#   · UGREEN 마우스: '원가 ₩38,777' → 매출가 ₩22,922 대신 38,777 을 읽어 탈락.
#   · 로코렌 파워뱅크: SKU '배터리 용량(mAh)' 기본 선택이 5000mAh → 10000mAh(34,336원) 행인데 5000mAh 원가 23,830 을 읽어 탈락.
#  해법: ① 현재가 전용 요소([class*="price-kr--current--"])에서 읽는다 ② 원가·'할인됨' 줄은 판매가로 읽지 않는다
#        ③ option_tokens(캐비넷 제목·상세의 용량·사이즈 토큰)가 현재 선택 SKU와 다르면 그 옵션을 클릭한 뒤 다시 읽는다.
ALI_PRICE_JS = """() => {
  const txt = (el) => String((el && (el.innerText || el.textContent)) || '').replace(/\\s+/g, ' ').trim();
  const q = (sels) => { for (const s of sels) { const els = [...document.querySelectorAll(s)].map(txt).filter(Boolean); if (els.length) return els; } return []; };
  const selected = [...document.querySelectorAll('[class*="sku-item--selected"]')].map(e => (e.getAttribute('title') || txt(e))).filter(Boolean);
  const skus = [...document.querySelectorAll('[class*="sku-item--text"], [class*="sku-item"] [title]')].map(e => (e.getAttribute('title') || txt(e))).filter(Boolean).slice(0, 80);
  return {
    current: q(['[class*="price-kr--current--"]', '[class*="price--current--"]', '[class*="currentPrice"]', '[class*="price--currentPriceText"]']),
    origin: q(['[class*="price-kr--originWrap"]', '[class*="originPrice"]', '[class*="price--originPrice"]']),
    selected: selected,
    skus: [...new Set(skus)],
    body: String(document.body.innerText || '').split('\\n').map(s => s.trim()).filter(Boolean).slice(0, 120)
  };
}"""

ALI_CLICK_OPTION_JS = """(tokens) => {
  const norm = (s) => String(s || '').toLowerCase().replace(/\\s+/g, '').replace(/,/g, '');
  const hasTok = (hay, tok) => {
    let i = hay.indexOf(tok);
    while (i >= 0) {
      const before = i === 0 ? '' : hay[i - 1];
      const after = i + tok.length >= hay.length ? '' : hay[i + tok.length];
      if (!/[0-9.]/.test(before) && !/[0-9a-z]/.test(after)) return true;
      i = hay.indexOf(tok, i + 1);
    }
    return false;
  };
  const els = [...document.querySelectorAll('[class*="sku-item"] [title], [class*="sku-item--text"]')];
  const clicked = [];
  for (const tok of (tokens || [])) {
    const t = norm(tok);
    if (!t) continue;
    const hit = els.find(e => hasTok(norm(e.getAttribute('title') || e.innerText), t));
    if (hit) { hit.click(); clicked.push(hit.getAttribute('title') || hit.innerText || ''); }
  }
  return clicked;
}"""

_ALI_MONEY_RE = re.compile(r"[₩$¥￥]\s*([0-9][0-9.,]*)")


def _ali_amount(text):
    """문자열에서 첫 통화 금액(float)만 꺼낸다."""
    m = _ALI_MONEY_RE.search(str(text or ""))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "").strip(".,"))
    except ValueError:
        return None


def ali_price_from_info(info: dict):
    """ALI_PRICE_JS 결과 → (판매가 float|None, 출처). 원가(strikethrough)·'할인됨' 금액은 판매가로 읽지 않는다.
    ① 현재가 전용 요소(price-kr--current--) 우선 ② 본문 줄 중 '원가'·'할인' 줄(과 '원가' 바로 다음 줄)을 뺀 단독 통화 금액 줄."""
    info = info if isinstance(info, dict) else {}
    for t in (info.get("current") or []):
        amt = _ali_amount(t)
        if amt is not None:
            return amt, "current"
    prev = ""
    for line in (info.get("body") or []):
        s = str(line or "").strip()
        if not s:
            continue
        if "원가" in s or "할인" in s:
            prev = s
            continue
        if prev == "원가":          # innerText 가 '원가' 와 '₩38,777' 을 다른 줄로 나눈 페이지(UGREEN 실측)
            prev = s
            continue
        if re.fullmatch(r"[₩$¥￥]\s?[0-9][0-9.,]*", s):
            amt = _ali_amount(s)
            if amt is not None:
                return amt, "body"
        prev = s
    return None, ""


def ali_option_selected(info: dict, tokens) -> bool:
    """현재 선택된 SKU(selected)가 목표 토큰(tokens) **전부**와 맞는가 — tokens 가 비면 True(옵션 지정 없음).
    2026-12-25 SHP v1.1(뮤즈 TASK-189 필수 보완 4): 하나만 맞아도 통과시키면 5000/10000mAh 나열 상품에서
    기본 선택 5000mAh 를 '맞음'으로 보고 클릭하지 않는다 → 목표 토큰 전부 일치(용량·사이즈 두 축이면 둘 다) 기준."""
    toks = [str(t or "").strip().lower().replace(" ", "").replace(",", "") for t in (tokens or []) if str(t or "").strip()]
    if not toks:
        return True
    sel = " ".join(str(x or "") for x in ((info or {}).get("selected") or [])).lower().replace(",", "")   # 품목 사이 공백은 남긴다(경계 검사용)
    return all(_ali_tok_in_text(t, sel) for t in toks)


def _ali_tok_in_text(tok: str, hay: str) -> bool:
    """부분 문자열 경계 매칭 — 앞 글자가 숫자·점이 아니고 뒤 글자가 숫자·영소문자가 아니어야 '맞음'.
    ('5000mAh' 가 선택 '15000mAh' 에 · '72L' 이 '172L' 에 · '2매' 가 '12매' 에 맞는 오탐을 막는다.)"""
    tok = str(tok or "").lower()
    hay = str(hay or "").lower()
    start = 0
    while tok:
        i = hay.find(tok, start)
        if i < 0:
            return False
        before = hay[i - 1] if i > 0 else ""
        after = hay[i + len(tok)] if i + len(tok) < len(hay) else ""
        if not re.match(r"[0-9.]", before) and not re.match(r"[0-9a-z]", after):
            return True
        start = i + 1
    return False


def aliexpress_product(ctx, params, deadline):
    """AliExpress 상품 상세 페이지 파싱"""
    url = (params or {}).get("url", "") or ""
    bad = check_url(url)
    if bad:
        return {"ok": False, "data": None, "error": bad, "needs_login": False, "_n": 0}

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {"ok": False, "data": None, "error": "deadline_exceeded", "needs_login": False, "_n": 0}
    timeout_ms = max(1000, min(PAGE_TIMEOUT_MS, int(remaining * 1000)))

    page = ctx.new_page()
    try:
        page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)

        body_text = page.inner_text("body")
        body_lower = body_text.lower()
        final_url = page.url or url

        if "/login" in final_url or ("sign in" in body_lower and "password" in body_lower):
            return {"ok": False, "data": None, "error": "needs_login", "needs_login": True, "_n": 0}

        if "₩" in body_text or "원" in body_text:
            currency = "KRW"
        elif "US $" in body_text or "$" in body_text or "USD" in body_text:
            currency = "USD"
        elif "¥" in body_text or "￥" in body_text or "CNY" in body_text:
            currency = "CNY"
        else:
            currency = "USD"

        # 2026-12-25 SHP — 알리 판매가 파싱(원가·미선택 기본 옵션가 오탐 수정).
        #   ① 가격 전용 요소(price-kr--current--)에서 현재가를 읽는다 ② 구매할 옵션(option_tokens)이 페이지에 있으면
        #   그 옵션을 클릭한 뒤 현재가를 다시 읽는다(예: 10000mAh 행 → 기본 선택 5000mAh 가 아니라 10000mAh 가격).
        option_tokens = [str(t).strip() for t in ((params or {}).get("option_tokens") or []) if str(t or "").strip()][:4]
        info = page.evaluate(ALI_PRICE_JS)
        option_clicked = ""
        if option_tokens and not ali_option_selected(info, option_tokens):
            try:
                clicked = page.evaluate(ALI_CLICK_OPTION_JS, option_tokens) or []
                option_clicked = " · ".join(str(x) for x in clicked)[:200]
                if clicked:
                    page.wait_for_timeout(1800)
                    info = page.evaluate(ALI_PRICE_JS)
            except Exception:  # noqa: BLE001 - 옵션 클릭 실패 → 처음 읽은 현재가로 계속
                option_clicked = ""
        price, price_source = ali_price_from_info(info)

        # 2026-12-21: '배송: 12월' 같은 날짜 문구를 배송비로 오인하지 않게 — 무료배송(0) 또는 통화기호·원 표기 금액만 인정
        shipping = None
        shipping_text = ""
        m_free = re.search(r"(무료\s*배송|배송비\s*무료|무료배송)", body_text)
        if m_free:
            shipping = 0.0
            shipping_text = m_free.group(1)
        else:
            for m_ship in re.finditer(r"(?:배송비|배송|Shipping)[^\n]{0,30}?([₩$¥￥]\s?[0-9][0-9.,]*|[0-9][0-9.,]*\s?(?:원|USD|KRW))", body_text, re.IGNORECASE):
                tail = body_text[m_ship.end():m_ship.end() + 2]
                if re.match(r"\s*(월|일|시간|%)", tail):
                    continue
                num = re.sub(r"[^0-9.,]", "", m_ship.group(1))
                try:
                    val = float(num.replace(",", "").strip(".,"))
                except ValueError:
                    continue
                if val <= 0 or val > 200000:
                    continue
                shipping = val
                shipping_text = m_ship.group(0)[:40]
                break
        if shipping is None:
            m_txt = re.search(r"배송[^\n]{0,30}", body_text)
            shipping_text = (m_txt.group(0) if m_txt else "")[:40]

        price_krw = price if currency == "KRW" else None

        try:
            title = (page.title() or "")[:200]
        except Exception:
            title = ""
        if not title:
            try:
                title = (page.inner_text("h1") or "")[:200]
            except Exception:
                title = ""

        images = page.eval_on_selector_all(
            "img",
            "els => els.map(e => (e.currentSrc || e.src || '')).filter(s => s && (s.startsWith('http://') || s.startsWith('https://')))"
        )
        images = list(dict.fromkeys(images or []))[:10]

        specs_text = body_text[:2000]
        data = {
            "title": title,
            "price": price,
            "currency": currency,
            "shipping": shipping,
            "shipping_text": shipping_text,
            "price_krw": price_krw,
            "price_source": price_source,
            "option_selected": list(info.get("selected") or []),
            "option_clicked": option_clicked,
            "images": images,
            "specs_text": specs_text,
            "url": final_url,
        }
        return {"ok": True, "data": data, "error": None, "needs_login": False, "_n": len(images)}
    except Exception as e:
        msg = (str(e) or type(e).__name__).strip().replace("\n", " ")
        error = "timeout" if "Timeout" in type(e).__name__ else msg[:300]
        return {"ok": False, "data": None, "error": error, "needs_login": False, "_n": 0}
    finally:
        try:
            page.close()
        except Exception:
            pass

TOOLS = {
    "fetch_page": fetch_page,
    "temu_search": temu_search,
    "itemscout_keyword": itemscout_keyword,
    "wholesale_1688": wholesale_1688,
    "domeggook_search": domeggook_search,
    "aliexpress_product": aliexpress_product,
    "aliexpress_search": aliexpress_search,
    "naver_datalab_keywords": naver_datalab_keywords,
    "naver_shopping_search": naver_shopping_search,
    "itemscout_trend": itemscout_trend
}


CHECK_PROFILE_SITES = (
    ("itemscout.io", "https://itemscout.io/"),
    ("1688.com", "https://www.1688.com/"),
    ("domeggook.com", "https://domeggook.com/"),
    ("aliexpress.com", "https://www.aliexpress.com/"),
)


def check_profile():
    cookies_path = os.path.join(PROFILE_DIR, "Default", "Network", "Cookies")
    sites = {name: {"logged_in": False, "usable": False, "login_required": name != "domeggook.com"} for name, _ in CHECK_PROFILE_SITES}
    
    # 프로필 디렉토리가 없으면 무조건 로그인 안 된 상태
    if not os.path.isdir(PROFILE_DIR):
        return {
            "profile_dir": PROFILE_DIR,
            "exists": False,
            "cookies_file": False,
            "sites": sites,
        }

    try:
        with sync_playwright() as p:
            ctx, browser, _profile = open_context(p)
            try:
                for name, url in CHECK_PROFILE_SITES:
                    page = None
                    try:
                        page = ctx.new_page()
                        page.goto(url, timeout=20000, wait_until="domcontentloaded")
                        page.wait_for_timeout(1500)
                        final_url = (page.url or "").lower()
                        body = page.inner_text("body")
                        body_lower = body.lower()
                        has_pw = False
                        try:
                            has_pw = bool(page.evaluate(
                                "() => Array.from(document.querySelectorAll('input[type=password]')).some(e => {"
                                " const r = e.getBoundingClientRect();"
                                " const s = window.getComputedStyle(e);"
                                " return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; })"
                            ))
                        except Exception:
                            has_pw = False
                        
                        # 사이트별 로그인 안내 문구 체크
                        login_phrase = False
                        if name == "itemscout.io":
                            login_phrase = ("로그인" in body_lower and "로그아웃" not in body_lower)
                        elif name == "1688.com":
                            login_phrase = ("登录" in body_lower or "请登录" in body_lower)
                        elif name == "domeggook.com":
                            login_phrase = ("로그인" in body_lower)
                        elif name == "aliexpress.com":
                            login_phrase = ("sign in" in body_lower or "로그인" in body_lower)
                        
                        is_login = ("/login" in final_url or "/signin" in final_url or has_pw or login_phrase)
                        # 도매꾹은 비로그인 검색·상세 조회가 가능해 미로그인을 치명적 실패로 보지 않는다
                        optional = (name == "domeggook.com")
                        sites[name] = {"logged_in": not is_login, "usable": (not is_login) or optional,
                                       "login_required": not optional}
                        if optional and is_login:
                            sites[name]["note"] = "비로그인 검색 가능"
                    except Exception:
                        sites[name] = {"logged_in": False, "usable": False, "login_required": name != "domeggook.com"}
                    finally:
                        if page is not None:
                            try:
                                page.close()
                            except Exception:
                                pass
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
                try:
                    if browser is not None:
                        browser.close()
                except Exception:
                    pass
    except Exception:
        pass
    return {
        "profile_dir": PROFILE_DIR,
        "exists": os.path.isdir(PROFILE_DIR),
        "cookies_file": os.path.isfile(cookies_path),
        "sites": sites,
    }


def _make_result(ok, tool, data, error, needs_login, elapsed_s, profile):
    result = {
        "ok": bool(ok),
        "tool": tool,
        "data": data,
        "error": error,
        "needs_login": bool(needs_login),
        "elapsed_s": round(float(elapsed_s), 3),
    }
    if profile == "none":
        result["profile"] = "none"
    return result


def run_tool(tool, params):
    start = time.monotonic()
    deadline = start + TOTAL_DEADLINE_S
    try:
        host = urllib.parse.urlparse((params or {}).get("url", "") or "").hostname or ""
    except Exception:
        host = ""

    avail = available_mb()
    if avail is not None and avail < MIN_AVAIL_MB:
        append_log(tool, host, False, 0)
        return _make_result(False, tool, None, "low_memory", False, time.monotonic() - start, None)

    ctx = None
    browser = None
    profile = None
    out = {"ok": False, "data": None, "error": "not_started", "needs_login": False, "_n": 0}
    try:
        with sync_playwright() as p:
            ctx, browser, profile = open_context(p)
            try:
                out = TOOLS[tool](ctx, params or {}, deadline) or out
            finally:
                try:
                    if ctx is not None:
                        ctx.close()
                except Exception:
                    pass
                try:
                    if browser is not None:
                        browser.close()
                except Exception:
                    pass
    except Exception as e:
        msg = (str(e) or type(e).__name__).strip().replace("\n", " ")[:300]
        out = {"ok": False, "data": None, "error": "browser_error: " + msg, "needs_login": False, "_n": 0}

    n = out.pop("_n", 0)
    append_log(tool, host, bool(out.get("ok")), n)
    return _make_result(
        out.get("ok"),
        tool,
        out.get("data"),
        out.get("error"),
        out.get("needs_login"),
        time.monotonic() - start,
        profile,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description="모아 직접 소싱 브라우저 도구")
    parser.add_argument("--tool", default="fetch_page", choices=sorted(TOOLS.keys()))
    parser.add_argument("--url", default=None)
    parser.add_argument("--params", default=None, help="JSON object string")
    parser.add_argument("--job", default=None, help="Path to JSON job file")
    parser.add_argument("--check-profile", action="store_true", help="Check profile directory status")
    args = parser.parse_args(argv)

    # --check-profile mode
    if args.check_profile:
        result = check_profile()
        print(json.dumps(result, ensure_ascii=False))
        return 0

    # --job mode
    if args.job:
        try:
            with open(args.job, "r", encoding="utf-8") as f:
                job = json.load(f)
            if not isinstance(job, dict):
                raise ValueError("Job must be a JSON object")
            tool = job.get("tool", "fetch_page")
            params = job.get("params", {})
            if not isinstance(params, dict):
                raise ValueError("params must be a JSON object")
        except Exception as e:
            result = {"ok": False, "error": f"bad_job: {str(e)[:200]}"}
            print(json.dumps(result, ensure_ascii=False))
            return 2
        result = run_tool(tool, params)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1

    # Legacy --tool/--url/--params mode
    params = {}
    if args.params:
        try:
            parsed = json.loads(args.params)
            if not isinstance(parsed, dict):
                raise ValueError("params must be a JSON object")
            params = parsed
        except Exception as e:
            result = _make_result(False, args.tool, None, "bad_params: " + str(e)[:200], False, 0.0, None)
            print(json.dumps(result, ensure_ascii=False))
            return 2
    if args.url:
        params["url"] = args.url

    result = run_tool(args.tool, params)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
