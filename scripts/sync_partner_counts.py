#!/usr/bin/env python3
"""인포크 링크 페이지의 제휴 상품 수를 세어 Supabase(channel_counts)에 올린다.

관제실 📊 채널 트래픽 탭의 인포크·쿠팡·알리 카드 보조 숫자(등록 상품 수)와
SNS 카드(인스타·스레드·유튜브 커뮤니티 누적 게시 수)를 채우는 하루 1회 배치.

  python3 scripts/sync_partner_counts.py                    # 세어서 저장
  python3 scripts/sync_partner_counts.py --dry-run           # 저장 없이 결과만 출력
  python3 scripts/sync_partner_counts.py --instagram 3 --threads 3 --youtube-community 0
                                                            # SNS 게시 수도 같은 쓰기로 갱신

동작
  1) https://link.inpock.co.kr/life.market HTML을 받아
     · link.coupang.com/...  → 쿠팡 파트너스 상품
     · s.click.aliexpress.com/e/... → 알리 제휴 상품
     을 '고유 링크' 기준으로 센다(같은 링크가 여러 번 나와도 1개).
  2) page 안의 모든 상품 카드(앵커) 수와 고유 링크 수를 함께 기록한다.
  3) Supabase public.channel_counts 에 upsert (인포크 합계 = 쿠팡 + 알리).
  4) SNS 인자를 주면 그 값도 같은 호출로 갱신한다. 안 주면 기존 값을 그대로 둔다.

환경변수
  SUPABASE_PAT                    (권장) Management API SQL 실행 — lab-messenger/scripts/sql_exec.py 와 같은 토큰
  LAB_MESSENGER_IOT_PUSH_TOKEN    (대안) 있으면 push_channel_counts RPC 로 저장
  LAB_MESSENGER_SUPABASE_URL      (선택) 기본 https://odqxvjmllpmpbqgrdeyv.supabase.co
  LAB_MESSENGER_SUPABASE_KEY      (선택) 공개 키(읽기 전용 비교용)

종료 코드: 0 저장 성공(변화 없음 포함) · 1 페이지 파싱/저장 실패(기존 값 유지)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import ssl
import urllib.error
import urllib.parse
import urllib.request

try:  # Windows(집 서버)에서 시스템 인증서 저장소에 중간 CA가 없어 SSL 검증이 실패하는 호스트 대응
    import certifi
    SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
except Exception:  # noqa: BLE001 - certifi 없으면 기본 검증 그대로
    SSL_CONTEXT = None
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
PAGE_URL = "https://link.inpock.co.kr/life.market"
PROJECT_REF = "odqxvjmllpmpbqgrdeyv"
SUPABASE_URL = os.getenv("LAB_MESSENGER_SUPABASE_URL", f"https://{PROJECT_REF}.supabase.co")
SUPABASE_KEY = os.getenv("LAB_MESSENGER_SUPABASE_KEY", "sb_publishable_C-tvYUG7dEcsb9mD3qygqA_0g58WkJk")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

COUPANG_RE = re.compile(r"link\.coupang\.com/(?:a|re/A)/[A-Za-z0-9]+")
ALI_RE = re.compile(r"s\.click\.aliexpress\.com/e/[A-Za-z0-9_]+")
ANCHOR_RE = re.compile(
    r'<a\b[^>]*href="(https://(?:link\.coupang\.com|s\.click\.aliexpress\.com)[^"]*)"', re.I)
MIN_EXPECTED_PRODUCTS = 5      # 이보다 적게 나오면 페이지 구조 변경으로 보고 저장하지 않는다


# ---------- 1) 페이지 파싱 ----------
def fetch_page(url: str = PAGE_URL) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=30, context=SSL_CONTEXT) as resp:
            if resp.status != 200:
                raise SystemExit(f"인포크 페이지 응답 HTTP {resp.status}")
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"인포크 페이지 요청 실패 HTTP {exc.code}")
    except urllib.error.URLError as exc:
        raise SystemExit(f"인포크 페이지 연결 실패: {exc.reason}")
    return raw.decode("utf-8", "replace")


def count_products(html: str) -> dict:
    coupang = sorted(set(COUPANG_RE.findall(html)))
    aliexpress = sorted(set(ALI_RE.findall(html)))
    anchors = ANCHOR_RE.findall(html)
    uniq_anchors = sorted({COUPANG_RE.search(h).group(0) if COUPANG_RE.search(h) else ALI_RE.search(h).group(0)
                           for h in anchors if COUPANG_RE.search(h) or ALI_RE.search(h)})
    return {
        "coupang": len(coupang),
        "aliexpress": len(aliexpress),
        "total": len(coupang) + len(aliexpress),
        "anchors": len(anchors),
        "unique_anchors": len(uniq_anchors),
        "links": {"coupang": coupang, "aliexpress": aliexpress, "duplicated": len(anchors) - len(uniq_anchors)},
        "page_bytes": len(html),
    }


# ---------- 2) 저장 ----------
def exec_sql(sql: str) -> object:
    token = os.environ.get("SUPABASE_PAT", "")
    if not token:
        raise SystemExit("SUPABASE_PAT 이 없습니다")
    api = f"https://api.supabase.com/v1/projects/{PROJECT_REF}/database/query"
    req = urllib.request.Request(api, data=json.dumps({"query": sql, "read_only": False}).encode(),
                                 method="POST")
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Supabase SQL 실패 HTTP {exc.code}: {exc.read().decode()[:300]}")


def sql_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def upsert_rows(rows: list[dict], source: str) -> None:
    """rows: [{platform, metric, label, count, source?, detail}] — 한 번의 SQL로 upsert.

    detail 이 비어 있으면 기존 detail 을 그대로 둔다(SNS 의 채널별 내역을 인자 실행이 지우지 않게).
    """
    values = []
    for r in rows:
        detail = json.dumps(r.get("detail") or {}, ensure_ascii=False)
        values.append("({}, {}, {}, {}, {}, {}::jsonb, now())".format(
            sql_literal(r["platform"]), sql_literal(r["metric"]), sql_literal(r["label"]),
            int(r["count"]), sql_literal(r.get("source") or source), sql_literal(detail)))
    sql = (
        "insert into public.channel_counts (platform, metric, label, count, source, detail, updated_at) values\n"
        + ",\n".join(values)
        + "\non conflict (platform) do update set count = excluded.count, metric = excluded.metric,"
          " label = excluded.label, source = excluded.source,"
          " detail = case when excluded.detail = '{}'::jsonb then public.channel_counts.detail else excluded.detail end,"
          " updated_at = now();"
    )
    exec_sql(sql)


def push_via_rpc(counts: dict) -> None:
    token = os.environ.get("LAB_MESSENGER_IOT_PUSH_TOKEN", "")
    if not token:
        raise SystemExit("SUPABASE_PAT 도 LAB_MESSENGER_IOT_PUSH_TOKEN 도 없습니다")
    body = {"p_token_hash": hashlib.sha256(token.encode()).hexdigest(), "p_counts": counts}
    req = urllib.request.Request(f"{SUPABASE_URL}/rest/v1/rpc/push_channel_counts",
                                 data=json.dumps(body).encode(), method="POST")
    req.add_header("apikey", SUPABASE_KEY)
    req.add_header("Authorization", "Bearer " + SUPABASE_KEY)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"push_channel_counts 실패 HTTP {exc.code}: {exc.read().decode()[:300]}")


def read_counts() -> dict:
    req = urllib.request.Request(f"{SUPABASE_URL}/rest/v1/rpc/get_channel_counts", data=b"{}", method="POST")
    req.add_header("apikey", SUPABASE_KEY)
    req.add_header("Authorization", "Bearer " + SUPABASE_KEY)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp) or {}
    except Exception:
        return {}


# ---------- 3) main ----------
def arg_int(argv: list[str], name: str) -> int | None:
    if name not in argv:
        return None
    i = argv.index(name)
    if i + 1 >= len(argv):
        raise SystemExit(f"{name} 뒤에 숫자가 필요합니다")
    try:
        value = int(argv[i + 1])
    except ValueError:
        raise SystemExit(f"{name} 값이 숫자가 아닙니다: {argv[i + 1]}")
    if value < 0:
        raise SystemExit(f"{name} 값은 0 이상이어야 합니다")
    return value


def main() -> int:
    argv = sys.argv[1:]
    dry = "--dry-run" in argv
    now = datetime.now(KST)
    source = f"{now.strftime('%Y-%m-%d %H:%M')} 인포크 페이지 자동 집계"

    html = fetch_page()
    found = count_products(html)
    if found["total"] < MIN_EXPECTED_PRODUCTS:
        print(f"[abort] 상품 링크가 {found['total']}개만 잡혔습니다 — 페이지 구조 변경 의심, 저장하지 않음",
              file=sys.stderr)
        return 1

    before = read_counts()
    prev_products = (before.get("products") or {}).get("inpock")

    detail = {
        "anchors": found["anchors"],
        "unique_anchors": found["unique_anchors"],
        "duplicated": found["links"]["duplicated"],
        "page_bytes": found["page_bytes"],
        "coupang_links": found["links"]["coupang"],
        "aliexpress_links": found["links"]["aliexpress"],
    }
    rows = [
        {"platform": "coupang", "metric": "products", "label": "쿠팡 파트너스",
         "count": found["coupang"], "detail": detail},
        {"platform": "aliexpress", "metric": "products", "label": "알리 제휴",
         "count": found["aliexpress"], "detail": detail},
    ]
    sns_args = {
        "instagram": arg_int(argv, "--instagram"),
        "threads": arg_int(argv, "--threads"),
        "youtube_community": arg_int(argv, "--youtube-community"),
    }
    labels = {"instagram": "인스타그램", "threads": "스레드", "youtube_community": "유튜브 커뮤니티"}
    for platform, value in sns_args.items():
        if value is not None:
            rows.append({"platform": platform, "metric": "posts", "label": labels[platform],
                         "count": value, "source": f"{now.strftime('%Y-%m-%d %H:%M')} 수동 실측(플랫폼 화면 확인)",
                         "detail": {}})

    summary = {
        "captured_at": now.isoformat(timespec="seconds"),
        "coupang": found["coupang"],
        "aliexpress": found["aliexpress"],
        "inpock_total": found["total"],
        "anchors": found["anchors"],
        "duplicated": found["links"]["duplicated"],
        "previous_inpock_total": prev_products,
        "delta": None if prev_products is None else found["total"] - int(prev_products),
        "sns_updated": {k: v for k, v in sns_args.items() if v is not None},
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))

    if dry:
        print("[dry-run] 저장하지 않았습니다")
        return 0

    if os.environ.get("SUPABASE_PAT"):
        upsert_rows(rows, source)
    else:
        counts = {r["platform"]: {"count": r["count"], "source": source, "detail": r["detail"]} for r in rows}
        push_via_rpc(counts)

    after = read_counts()
    products = after.get("products") or {}
    sns = after.get("sns") or {}
    print(f"saved · 인포크 상품 {products.get('inpock', '-')}개 "
          f"(쿠팡 {products.get('coupang', '-')} / 알리 {products.get('aliexpress', '-')}) · "
          f"SNS 누적 {sns.get('total', '-')}건 "
          f"(인스타 {sns.get('instagram', '-')} · 스레드 {sns.get('threads', '-')} · "
          f"유튜브 커뮤니티 {sns.get('youtube_community', '-')})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
