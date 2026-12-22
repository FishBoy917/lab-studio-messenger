# -*- coding: utf-8 -*-
"""mw_websearch.py — 무료 웹 검색(Naver 웹 HTML) · 페이지 본문 확인 · 프롬프트 블록.

연결: mw_task_report(generate_task_report — 조사 보고 기본 경로) · mw_handle(메신저 사실 질문)

- Gemini `google_search` 그라운딩은 무료 한도 429로 실패(2026-12-22 실측)라 쓰지 않는다.
- Naver 웹 검색 HTML(`search.naver.com/search.naver?where=web&query=...`)을 파싱해
  제목·URL·요약을 뽑는다. 웹 문서가 0건이면 같은 페이지의 외부 언론·블로그 링크를 폴백으로 뽑는다.
- 표준 라이브러리만 사용한다.
"""
from __future__ import annotations

from worker.mw_web_lookup import web_lookup  # 다중 통로 체인 검색
import html as _html
import re
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
NAVER_WEB_URL = "https://search.naver.com/search.naver?where=web&query={q}"

_NAVER_NOISE = ("Keep에 저장", "Keep에 바로가기", "출처 정보", "AI 생성", "네이버가 AI를 활용",
                "자세히 보기", "도움말", "로그인", "이미지", "동영상", "지도", "VIEW")
_BLOCKED_HOSTS = ("naver.com", "naver.net", "pstatic.net", "navercorp.com")

# 메신저 글에서 웹 조회가 필요한 '사실 확인·조사' 질문인지 — 일상 대화·인사·상태 확인은 제외(2026-12-22 G-4)
RESEARCH_INTENT_RE = re.compile(
    r"조사|리서치|검색|알아\s*봐|알아봐|찾아\s*봐|찾아봐|"
    r"무엇인지|무엇인가|무엇이고|무슨\s*(?:제품|물건|기능|서비스|회사|앱)|"
    r"어디에\s*(?:쓰|사용|쓸)|어떻게\s*(?:쓰|사용)|용도|정체|뭐(?:야|인지|임|하는)|뭔지|"
    r"공식\s*(?:사이트|페이지|홈페이지)|본사\s*(?:페이지|사이트)|출시일|가격"
)
_SMALL_TALK_RE = re.compile(
    r"^\s*(?:안녕|하이|헬로|반가|고마|감사|수고|잘\s*하고|굿|오케이|오키|네|예|응|ㅇㅇ|맞아|그래|알겠|ㅋㅋ)"
)
_STATUS_RE = re.compile(
    r"잘\s*있(?:나요|는지|어요|습니까|니|냐)|잘\s*지내|(?:대답|답변|응답|답)\s*(?:하세요|해\s*주세요|해\s*줘|해라)|"
    r"출석\s*체크|출석체크|대기\s*(?:상태|중)|상태\s*(?:확인|점검|알려|보고)|계세요|계신가요|있으신가요"
)
# 질문 문장에서 검색어만 남길 때 — 첫 의문·조사 동사 앞에서 자른다.
_QUESTION_CUT_RE = re.compile(
    r"(?:이|가|은|는|을|를)?\s*(?:무엇|뭐|뭔|어디|어떻게|어떤|조사|리서치|검색|알아|찾아|확인|분석|정리|요약|소개).*$"
)
_PARTICLE_TAIL_RE = re.compile(r"(?:이|가|은|는|을|를|의|에|에서|으로|로|과|와|도|만)$")


def _get(url: str, data: bytes | None = None, timeout: int = 20) -> str:
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.7",
        "Accept": "text/html,application/xhtml+xml"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    for enc in ("utf-8", "euc-kr", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _text(fragment: str) -> str:
    s = re.sub(r"<script.*?</script>", " ", fragment, flags=re.S | re.I)
    s = re.sub(r"<style.*?</style>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<noscript.*?</noscript>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = _html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def _is_external(url: str) -> bool:
    host = urllib.parse.urlparse(url).netloc.lower()
    if not host:
        return False
    return not any(host == h or host.endswith("." + h) for h in _BLOCKED_HOSTS)


def _clean_title(s: str) -> str:
    return re.sub(r"\s*[-–|:]\s*NAVER.*$", "", str(s or "")).strip()


def clean_query(text: str, limit: int = 60) -> str:
    """검색어 정제 — 태그·따옴표·URL 제거, 공백 정리, 길이 제한."""
    q = re.sub(r"\[[^\]]*\]|【[^】]*】|\([^)]*\)", " ", str(text or ""))
    q = re.sub(r"https?://\S+", " ", q)
    q = re.sub(r"[\"'`“”‘’]", " ", q)
    q = re.sub(r"\s+", " ", q).strip(" -—·:,")
    return q[:limit].strip()


def query_from_text(text: str, limit: int = 50) -> str:
    """질문 문장 → 검색어. 첫 의문·조사 동사 앞에서 자르고 끝 조사를 뗀다.
    예: '보이스탭이 무엇이고 배달 현장에서 어떻게 쓰는지 알아봐' → '보이스탭'."""
    t = str(text or "").strip()
    t = re.sub(r"https?://\S+", " ", t)
    m = _QUESTION_CUT_RE.search(t)
    if m and m.start() >= 2:
        t = t[:m.start()]
    t = _PARTICLE_TAIL_RE.sub("", t.strip()).strip()
    if len(t) < 2:
        t = str(text or "").strip()
    return clean_query(t, limit)


def needs_web_lookup(body: str) -> bool:
    """메신저 글에 웹 조회가 필요한 사실·조사 질문이 있는지(인사·상태 확인·잡담은 False)."""
    text = str(body or "").strip()
    if len(text) < 4:
        return False
    if _SMALL_TALK_RE.match(text) or _STATUS_RE.search(text):
        return False
    return bool(RESEARCH_INTENT_RE.search(text))


def parse_naver_web(html: str, max_results: int = 6) -> list[dict]:
    """Naver 웹 결과 페이지 HTML → [{'title','url','snippet','engine': 'naver'}]."""
    out: list[dict] = []
    seen: set[str] = set()
    for block in html.split("fds-web-doc-root")[1:]:
        block = block[:30000]
        hrefs = [_html.unescape(h).split("#")[0] for h in re.findall(r'href="(https?://[^"]+)"', block)]
        cands: list[str] = []
        for h in hrefs:
            if _is_external(h) and h not in seen and h not in cands:
                cands.append(h)
        if not cands:
            continue
        # 가장 구체적인 URL(경로+쿼리가 긴 것)을 대표 링크로 고른다
        url = max(cands, key=lambda u: len(urllib.parse.urlparse(u).path) + len(urllib.parse.urlparse(u).query))
        txt = _text(block)
        if '">' in txt:  # 블록 앞 class="..." 조각 제거
            txt = txt.split('">', 1)[1]
        segs = [s.strip(" ·›") for s in txt.split("새 창 열림") if s.strip()]
        title = ""
        snips: list[str] = []
        for s in segs:
            if "›" in s:
                continue
            if any(s.startswith(n) for n in _NAVER_NOISE) or "Keep에" in s or "네이버가 AI를" in s:
                continue
            if s == "Google Play":
                continue
            if not title and 2 <= len(s) <= 100 and not re.fullmatch(r"[\d.()]+", s):
                title = s
                continue
            if len(s) >= 2:
                snips.append(s)
        snip = re.sub(r"<div.*$", "", " ".join(snips)).strip()[:350]
        if not title:
            title = urllib.parse.urlparse(url).netloc
        seen.add(url)
        out.append({"title": _clean_title(title)[:100], "url": url, "snippet": snip, "engine": "naver"})
        if len(out) >= max_results:
            break
    return out


def parse_naver_links(html: str, max_results: int = 4) -> list[dict]:
    """웹 문서가 0건인 페이지(쇼핑 편중 등) — 외부 언론·블로그 링크만 폴백 추출."""
    out: list[dict] = []
    seen: set[str] = set()
    for m in re.finditer(r'href="(https?://[^"]+)"', html):
        url = _html.unescape(m.group(1)).split("#")[0]
        parsed = urllib.parse.urlparse(url)
        host = parsed.netloc.lower()
        if not host or "pstatic" in host:
            continue
        if host.endswith("naver.com") or host.endswith("naver.net"):
            continue  # 폴백은 외부 언론·블로그만
        if parsed.path in ("", "/") or url in seen:
            continue
        seen.add(url)
        ctx = _text(html[max(0, m.start() - 200): m.start() + 1600])[:220]
        out.append({"title": host, "url": url, "snippet": ctx, "engine": "naver-links"})
        if len(out) >= max_results:
            break
    return out


def web_search(query: str, max_results: int = 6, timeout: int = 20) -> list[dict]:
    """무료 웹 검색 — Naver 웹 HTML. 실패·0건이면 빈 목록."""
    q = clean_query(query)
    if not q:
        return []
    try:
        html = _get(NAVER_WEB_URL.format(q=urllib.parse.quote(q)), timeout=timeout)
    except Exception:  # noqa: BLE001 - 네트워크 오류는 빈 결과로(호출부 가드가 처리)
        return []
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
    return uniq[:max_results]


def fetch_page_text(url: str, max_chars: int = 2500, timeout: int = 20) -> str:
    """결과 URL의 본문 텍스트(태그 제거) — 공식 페이지·상세 스펙 확인용. 실패하면 ''."""
    try:
        html = _get(url, timeout=timeout)
    except Exception:  # noqa: BLE001
        return ""
    return _text(html)[:max_chars]


def search_and_fetch(query: str, max_results: int = 6, fetch_top: int = 2,
                     max_chars: int = 2500) -> tuple[list[dict], list[tuple[str, str]]]:
    """검색(다중 통로 체인) + 상위 fetch_top건 본문 확인 → (결과 목록, [(url, 본문텍스트)])."""
    results = web_lookup(query, max_results=max_results)["results"]
    pages: list[tuple[str, str]] = []
    for r in results[:fetch_top]:
        text = fetch_page_text(r["url"], max_chars=max_chars)
        if text and len(text) >= 80:
            pages.append((r["url"], text))
    return results, pages


def format_search_context(query: str, results: list[dict],
                          pages: list[tuple[str, str]] | None = None) -> str:
    """프롬프트에 넣을 [웹 검색 결과]·[확인한 페이지 본문] 블록(추측 차단 문구 포함)."""
    lines = ["", "[웹 검색 결과 — 실시간 조회]", f"검색어: {query}"]
    if not results:
        lines.append("검색 결과 0건 — 직접 확인 불가. 지어내지 말고 '확인한 자료 없음(이유)'이라고 쓰라.")
        return "\n".join(lines)
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. {r.get('title', '')}")
        lines.append(f"   URL: {r.get('url', '')}")
        if r.get("text"):  # Gemini 그라운딩 답변 텍스트
            lines.append(f"   검색 답변: {str(r.get('text'))[:1200]}")
        elif r.get("snippet"):
            lines.append(f"   요약: {str(r.get('snippet'))[:300]}")
    if pages:
        lines.append("")
        lines.append("[확인한 페이지 본문]")
        for url, text in pages:
            lines.append(f"- {url}")
            lines.append(f"  {str(text)[:1200]}")
    lines.append("위 검색 결과·확인한 본문에 실제로 있는 내용만 쓰고, 거기에 없는 사실·숫자·스펙·URL은 절대 지어내지 말라.")
    return "\n".join(lines)
