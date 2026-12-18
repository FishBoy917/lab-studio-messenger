import argparse
import json
from datetime import datetime
import urllib.request
import xml.etree.ElementTree as ET


def fetch_feed(url: str, timeout: float = 10.0) -> list[dict]:
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            xml_data = response.read()
        root = ET.fromstring(xml_data)

        items = []
        # RSS 2.0 <item>, Atom <entry>
        # Find all items/entries handling namespaces or simple tags
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if tag == "item" or tag == "entry":
                title = ""
                link = ""
                published = ""
                for child in elem:
                    ctag = child.tag.split("}")[-1]
                    if ctag == "title" and child.text:
                        title = child.text.strip()
                    elif ctag == "link":
                        if child.text:
                            link = child.text.strip()
                        elif "href" in child.attrib:
                            link = child.attrib["href"].strip()
                    elif ctag in (
                        "pubDate",
                        "published",
                        "updated",
                        "date",
                    ) and child.text:
                        published = child.text.strip()

                if title:
                    # Normalize published date string to YYYY-MM-DD if possible
                    pub_date = published[:10]
                    items.append(
                        {"title": title, "link": link, "published": pub_date}
                    )
        return items
    except Exception:
        return []


def filter_items(
    items: list[dict], keywords: list[str], today: str
) -> list[dict]:
    filtered = []
    for item in items:
        title = item.get("title", "")
        link = item.get("link", "")
        published = item.get("published", "")

        # ① title length >= 10
        if len(title) < 10:
            continue

        # ② published date matches today
        if published != today:
            continue

        # ③ contains at least one keyword
        if keywords:
            matched = any(kw in title for kw in keywords)
            if not matched:
                continue

        filtered.append(item)
    return filtered


def main():
    parser = argparse.ArgumentParser(description="News Watch RSS Fetcher & Filter")
    parser.add_argument(
        "--feeds", nargs="+", default=[], help="List of RSS/Atom feed URLs"
    )
    parser.add_argument(
        "--keywords",
        default="",
        help="Comma-separated keywords to filter titles",
    )
    parser.add_argument(
        "--today",
        default=datetime.now().strftime("%Y-%m-%d"),
        help="Target date YYYY-MM-DD",
    )
    args = parser.parse_args()

    keywords = [kw.strip() for kw in args.keywords.split(",") if kw.strip()]

    all_items = []
    for feed_url in args.feeds:
        items = fetch_feed(feed_url)
        passed = filter_items(items, keywords, args.today)
        all_items.extend(passed)

    output = {
        "feeds": len(args.feeds),
        "passed": all_items,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
