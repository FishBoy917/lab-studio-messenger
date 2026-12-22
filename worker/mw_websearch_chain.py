# -*- coding: utf-8 -*-
"""mw_websearch_chain.py — 다중 통로 웹 검색 폴백 체인 (2026-12-22 G-8).
대표님 지시: "여러 개의 통로를 만들고 하나가 안 되면 다음으로 넘어가는 방식으로"
 ① gemini-grounding  (Gemini google_search 그라운딩 — 무료 한도 열려 있을 때만 · 429면 즉시 패스 - 통로)
 ② naver-web         (Naver 웹 검색 HTML)
 ③ google-news-rss   (Google News RSS · 인용 검색 우선 - 일반)
한 통로가 0건/429/오류면 WARN 로그를 남기고 자동으로 다음 통로로 넘어간다.  연결: mw_websearch.web_lookup → 이 모듈의 web_lookup · mw_gemini(call_gemini_report) · mw_core(log)
"""
from __future__ import annotations

import html as _html
import re
import urllib.parse

from mw_core import log
from mw_websearch import NAVER_WEB_URL, _get, clean_query, parse_naver_links, parse_naver_web

GNEWS_RSS_URL = "https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"
SEARCH_PROVIDERS = ("gemini-grounding", "naver-web", "google-news-rss")


def _provider_gemini(query: str, max_results: int = 6, timeout: int = 20) -> dict:
    """① Gemini google_search 그라운딩 — 근거 URL(groundingChunks)이 1건 이상일 때만 성공."""
    try:
        from mw_gemini import TASK_REPORT_MODELS, call_gemini_report
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": f"import:{str(error)[:80]}"}
    persona = "너는 웹 검색 조사원이다. 검색 결과에 실제로 있는 사실만 한국어로 간결하게 정리한다."
    prompt = (f"'{query}'에 대해 검색해서 핵심 사실을 5줄 이내로 정리하고 출처를 붙여라. "
              "검색으로 확인되지 않은 내용은 쓰지 마라.")
    try:
        text, uris = call_gemini_report(TASK_REPORT_MODELS[0], persona, prompt, search=True)
    except Exception as error:  # noqa: BLE001 - 429(무료 한도)면 여기서 즉시 실패 -> 다음 통로
        return {"ok": False, "reason": str(error)[:160]}
    uris = [str(u) for u in (uris or []) if str(u).strip()]
    if not uris:
        return {"ok": False, "reason": "grounding sources=0"}
    results = [{"title": f"Gemini 검색 그라운딩 {i}", "url": u, "snippet": "", "engine": "gemini-grounding"}
               for i, u in enumerate(uris[:max_results], 1)]
    results[0]["text"] = (text or "")[:1200]
    return {"ok": True, "results": results, "pages": []}


def _provider_naver(query: str, max_results: int = 6, timeout: int = 20) -> dict:
    """② Naver 웹 HTML — 문서 블록 파싱, 0건이면 외부 언론·블로그 링크 폴백."""
    try:
        html = _get(NAVER_WEB_URL.format(q=urllib.parse.quote(query)), timeout=timeout)
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "reason": str(error)[:120]}
    results = parse_naver_web(html, max_results)
    if not results:
        results = parse_naver_links(html, max_results=4)
    uniq: list[dict] = []
    seen: set[str] = set()
    for r in results:
        if r["url"] in seen:
            continue
        seen.add(r["url"])
        uniq.append(r)
    return {"ok": True, "results": uniq[:max_results], "pages": []}


def _parse_rss_items(xml_text: str, max_results: int = 6) -> list[dict]:
    out: list[dict] = []
    for it in re.findall(r"<item>(.*?)</item>", xml_text or "", flags=re.S):
        def _field(tag: str) -> str:
            m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", it, flags=re.S)
            return _html.unescape(m.group(1)).strip() if m else ""
        title, link = _field("title"), _field("link")
        if not title or not link:
            continue
        desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", _field("description"))).strip()
        src = _field("source")
        out.append({"title": title[:100], "url": link,
                    "snippet": ((src + " · ") if src else "") + desc[:250],
                    "engine": "google-news-rss"})
        if len(out) >= max_results:
            break
    return out


def _provider_gnews(query: str, max_results: int = 6, timeout: int = 20) -> dict:
    """③ Google News RSS — 뉴스 전용 백업(서버 200 실측). 인용 검색 우선 -> 0건이면 일반 검색."""
    items: list[dict] = []
    for q in (f'"{query}"', query):
        try:
            xml = _get(GNEWS_RSS_URL.format(q=urllib.parse.quote(q)), timeout=timeout)
        except Exception as error:  # noqa: BLE001
            return {"ok": False, "reason": str(error)[:120]}
        items = _parse_rss_items(xml, max_results)
        if items:
            break
    return {"ok": True, "results": items, "pages": []}


def web_lookup(query: str, max_results: int = 6, timeout: int = 20) -> dict:
    """다중 통로 웹 조회 — ① gemini-grounding -> ② naver-web -> ③ google-news-rss.
    실패·0건·429면 WARN 로그를 남기고 자동으로 다음 통로로 넘어간다."""
    q = clean_query(query)
    out: dict = {"query": q, "provider": "", "results": [], "tried": []}
    if not q:
        return out
    for name, fn in (("gemini-grounding", _provider_gemini), ("naver-web", _provider_naver),
                     ("google-news-rss", _provider_gnews)):
        try:
            res = fn(q, max_results, timeout)
        except Exception as error:  # noqa: BLE001
            res = {"ok": False, "reason": f"{type(error).__name__}: {str(error)[:100]}"}
        if res.get("ok") and res.get("results"):
            out["provider"] = name
            out["results"] = list(res["results"])[:max_results]
            out["tried"].append(f"{name}:ok:{len(out['results'])}")
            log("INFO", f"웹 검색 통로 성공 [{name}] {q!r} → {len(out['results'])}건")
            return out
        why = str(res.get("reason") or "0건")[:120]
        out["tried"].append(f"{name}:fail:{why[:80]}")
        log("WARN", f"웹 검색 통로 실패 [{name}] {q!r} → {why} — 다음 통로로")
    return out
