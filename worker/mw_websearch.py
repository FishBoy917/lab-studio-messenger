# -*- coding: utf-8 -*-
"""mw_websearch.py — 무료 웹 검색(Naver 웹 HTML) · 페이지 본문 확인 · 프롬프트 블록.

연결: mw_task_report(generate_task_report — 조사 보고 기본 경로) · mw_handle(메신저 사실 질문)

- Gemini `google_search` 그라운딩은 무료 한도 429로 실패(2026-12-22 실측)라 쓰지 않는다.
- Naver 웹 검색 HTML(`search.naver.com/search.naver?where=web&query=...`)을 파싱해
  제목·URL·요약을 뽑는다. 웹 문서가 0건이면 같은 페이지의 외부 언론·블로그 링크를 폴백으로 뽑는다.
- 표준 라이브러리만 사용한다.
"""
from __future__ import annotations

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

# 2026-12-22: 직전 대화를 가리키는 후속 글("이건·그거·방금·위 내용"…) — 새 검색어를 만들지 말고
# 같은 방의 직전 대표님 글에서 주제어(예: 보이스탭)를 이어받는다.
#   · ANAPHORA_RE  — 대명사·지시어(스스로 주제를 못 됨. 무조건 직전 주제를 이어받는다)
#   · RECENT_MARK_RE — 시점 표시("방금·아까"). 자기 주제어가 있으면 그대로 쓰고, 없을 때만 이어받는다.
ANAPHORA_RE = re.compile(
    r"(?:^|[\s(\[\]'\"])"
    r"(?:이건|이거|이것|그건|그거|그것|저건|저거|저것|"
    r"이\s*제품|이\s*상품|이\s*주제|이\s*내용|이\s*채널|그\s*제품|그\s*상품|그\s*주제|그\s*채널|"
    r"위\s*내용|위\s*글|위\s*건|해당)"
    r"(?:은|는|도|만|이|가|을|를|의|에|에서|으로|로|과|와)?(?=[\s,.;:!?)\]\"'…]|$)"
)
RECENT_MARK_RE = re.compile(r"(?:^|[\s(\[\]'\"])(?:방금|아까|앞서|위에서|조금\s*전|전에\s*말한)")
# 검색어에서 주제어가 못 되는 업무·요청·지시어 단어 — 이것만 있으면 '주제어 없음'으로 본다.
_GENERIC_TOPIC_RE = re.compile(
    r"^(?:수시로|소싱|제작|사전|조사|리서치|검색|재조사|의뢰|상품\s*안내|상품안내|상품|안내|쇼츠|대본|채널|"
    r"분석|기획|정리|확인|검토|진행|부탁|요청|해줘|해주세요|알려줘|찾아봐|알아봐|봐줘|"
    r"이건|이거|이것|그건|그거|그것|저건|저거|저것|그|이|저|위|대상|아닌|위한|대한|관련|이런|그런|어떤|"
    r"무엇|등|것|수|때|건|용|방금|아까|앞서|해당|주제|제품|채널|내용|글)"
)


def has_own_topic(query: str) -> bool:
    """검색어 안에 문맥 없이도 통하는 주제어(고유명사류)가 있는지.

    '보이스탭' → True · '조사해줘'·'이건 소싱 대상이 아닌 쇼츠 제작 사전' → False.
    """
    for token in re.split(r"\s+", str(query or "").strip()):
        tok = _PARTICLE_TAIL_RE.sub("", token).strip(" -—·:,")
        if len(tok) >= 2 and not _GENERIC_TOPIC_RE.match(tok):
            return True
    return False


def contextual_query(body: str, history: list[dict] | None = None, limit: int = 50) -> str:
    """현재 글 → 웹 검색어. 글이 직전 대화를 가리키거나('이건·그거·방금·위 내용'…) 주제어 없이
    업무 단어만 있으면 같은 방의 직전 대표님 글에서 검색어를 이어받는다.

    예: '보이스탭이 무엇이고…' 다음의 '이건 소싱 대상이 아닌 … 사전 조사 의뢰 예요' → '보이스탭'.
    """
    text = str(body or "")
    q = query_from_text(text, limit)
    if not (ANAPHORA_RE.search(text) or RECENT_MARK_RE.search(text) or not has_own_topic(q)):
        return q
    if RECENT_MARK_RE.search(text) and not ANAPHORA_RE.search(text) and has_own_topic(q):
        return q  # '방금 보이스탭 찾아봐' — 자기 주제어가 있으니 그대로 검색
    for item in reversed(history or []):
        if item.get("sender_type") != "representative":
            continue
        prev = str(item.get("body") or "").strip()
        if not prev or prev.startswith("[💎"):
            continue
        prev_q = query_from_text(prev, limit)
        if prev_q and not ANAPHORA_RE.search(prev) and has_own_topic(prev_q):
            return prev_q
    return q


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


def web_lookup(query: str, max_results: int = 6, timeout: int = 20) -> dict:
    """다중 통로 폴백 체인(G-8) — ① Gemini 그라운딩 → ② Naver 웹 HTML → ③ Google News RSS.
    체인 구현은 worker/mw_websearch_chain.py 에 위임한다."""
    from mw_websearch_chain import web_lookup as _chain_lookup
    return _chain_lookup(query, max_results=max_results, timeout=timeout)


def web_search(query: str, max_results: int = 6, timeout: int = 20) -> list[dict]:
    """무료 웹 검색(다중 통로 체인) — 결과 목록만 반환."""
    return web_lookup(query, max_results=max_results, timeout=timeout)["results"]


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
