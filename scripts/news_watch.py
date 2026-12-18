import argparse
import json
from datetime import datetime, timezone, timedelta
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
import sys

def fetch_feed(url: str, timeout: float = 10.0) -> list[dict]:
    """RSS/Atom 피드를 가져와 제목, 링크, 발행일시를 추출합니다.

    Args:
        url: RSS/Atom 피드 URL.
        timeout: 요청 타임아웃 (초).

    Returns:
        추출된 항목 목록. 각 항목은 {"title": str, "link": str, "published": str} 형태입니다.
        실패 시 빈 목록을 반환합니다.
    """
    items = []
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            xml_data = response.read()
        root = ET.fromstring(xml_data)

        # 네임스페이스를 고려하여 태그를 찾습니다.
        # RSS 2.0 <item>, Atom <entry>
        for elem in root.findall(".//item") or root.findall(".//entry"):
            title = ""
            link = ""
            published_dt = None
            summary = ""

            for child in elem:
                tag = child.tag.split("}")[-1]
                text = child.text.strip() if child.text else ""

                if tag == "title" and text:
                    title = text
                elif tag == "link":
                    if text:
                        link = text
                    elif "href" in child.attrib:
                        link = child.attrib["href"].strip()
                elif tag in ("pubDate", "published", "updated", "date") and text:
                    try:
                        # RFC 2822 형식 또는 ISO 8601 형식 파싱 시도
                        dt = parsedate_to_datetime(text)
                        if dt.tzinfo is None:
                            # Timezone 정보가 없으면 UTC로 간주 (일반적인 RSS pubDate)
                            dt = dt.replace(tzinfo=timezone.utc)
                        published_dt = dt.astimezone(timezone(timedelta(hours=9))) # KST로 변환
                    except Exception:
                        # 파싱 실패 시 원본 텍스트 유지 (날짜 비교는 실패할 수 있음)
                        published_dt = text # Fallback to raw text if parsing fails

                elif tag in ("description", "summary") and text:
                    summary = text

            if title and link and published_dt:
                published_iso = ""
                if isinstance(published_dt, datetime):
                    published_iso = published_dt.date().isoformat()
                elif isinstance(published_dt, str): # Fallback from parsing failure
                    published_iso = published_dt[:10] # Attempt to get YYYY-MM-DD

                if published_iso: # Only add if we have a valid date string
                    items.append(
                        {"title": title, "link": link, "published": published_iso, "summary": summary}
                    )
    except urllib.error.URLError as e:
        print(f"[Error] Failed to fetch feed {url}: {e}", file=sys.stderr)
    except ET.ParseError as e:
        print(f"[Error] Failed to parse XML from {url}: {e}", file=sys.stderr)
    except Exception as e:
        print(f"[Error] An unexpected error occurred for {url}: {e}", file=sys.stderr)
    return items


def filter_items(
    items: list[dict], keywords: list[str], today: str
) -> list[dict]:
    """주어진 조건에 따라 항목을 필터링합니다.

    조건:
    1. 제목 또는 요약에 키워드 중 하나 이상 포함.
    2. 발행 날짜(YYYY-MM-DD)가 today 와 일치.
    3. 제목 길이가 10자 이상.

    Args:
        items: 필터링할 항목 목록.
        keywords: 필터링에 사용할 키워드 목록.
        today: 비교할 날짜 문자열 (YYYY-MM-DD).

    Returns:
        필터링된 항목 목록.
    """
    filtered = []
    for item in items:
        title = item.get("title", "")
        summary = item.get("summary", "")
        published = item.get("published", "")

        # 1. 제목 길이가 10자 이상인지 확인
        if len(title) < 10:
            continue

        # 2. 발행 날짜가 today 와 일치하는지 확인
        if published != today:
            continue

        # 3. 제목 또는 요약에 키워드 중 하나 이상 포함되는지 확인
        if keywords:
            search_text = f"{title} {summary}".lower()
            matched = any(kw.lower() in search_text for kw in keywords)
            if not matched:
                continue

        filtered.append(item)
    return filtered


def main():
    parser = argparse.ArgumentParser(description="News Watch RSS Fetcher & Filter")
    parser.add_argument(
        "--feeds",
        nargs="+",
        default=[],
        help="List of RSS/Atom feed URLs to fetch.",
    )
    parser.add_argument(
        "--keywords",
        default="",
        help="Comma-separated keywords to filter titles and summaries.",
    )
    # 기본값으로 현재 KST 날짜를 사용합니다.
    parser.add_argument(
        "--today",
        default=datetime.now(timezone(timedelta(hours=9))).date().isoformat(),
        help="Target date in YYYY-MM-DD format. Defaults to today in KST.",
    )
    args = parser.parse_args()

    keywords = [kw.strip() for kw in args.keywords.split(",") if kw.strip()]

    all_passed_items = []
    for feed_url in args.feeds:
        items = fetch_feed(feed_url)
        passed = filter_items(items, keywords, args.today)
        all_passed_items.extend(passed)

    output = {
        "feeds_processed": len(args.feeds),
        "keywords_used": keywords,
        "target_date": args.today,
        "passed_items": all_passed_items,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
