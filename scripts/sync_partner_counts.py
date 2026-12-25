#!/usr/bin/env python3
"""SNS 누적 게시 수(인스타·스레드·유튜브 커뮤니티)를 Supabase(channel_counts)에 올린다.

2026-12-25 IP: 인포크(life.market) 페이지 스크랩 폐기 — 제휴 상품 수는 이 스크립트가 아니라
자체 허브(public.commerce_products 활성 상품) 기준으로 get_channel_counts() 가 자동 집계한다.

  python3 scripts/sync_partner_counts.py --instagram 3 --threads 3 --youtube-community 0
  python3 scripts/sync_partner_counts.py --dry-run --instagram 3

동작
  1) --instagram / --threads / --youtube-community 로 준 SNS 게시 수만 public.channel_counts 에 upsert.
  2) 인자를 하나도 안 주면 아무것도 바꾸지 않고 종료한다(0 · 변화 없음).
  3) 저장 뒤 get_channel_counts() 를 다시 읽어 SNS 합계를 출력한다.

환경변수
  SUPABASE_PAT                    (권장) Management API SQL 실행 — lab-messenger/scripts/sql_exec.py 와 같은 토큰
  LAB_MESSENGER_IOT_PUSH_TOKEN    (대안) 있으면 push_channel_counts RPC 로 저장
  LAB_MESSENGER_SUPABASE_URL      (선택) 기본 https://odqxvjmllpmpbqgrdeyv.supabase.co
  LAB_MESSENGER_SUPABASE_KEY      (선택) 공개 키(읽기 전용 비교용)

종료 코드: 0 저장 성공(변화 없음 포함) · 1 저장 실패(기존 값 유지)
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
PROJECT_REF = "odqxvjmllpmpbqgrdeyv"
SUPABASE_URL = os.getenv("LAB_MESSENGER_SUPABASE_URL", f"https://{PROJECT_REF}.supabase.co")
SUPABASE_KEY = os.getenv("LAB_MESSENGER_SUPABASE_KEY", "sb_publishable_C-tvYUG7dEcsb9mD3qygqA_0g58WkJk")
SNS_LABELS = {"instagram": "인스타그램", "threads": "스레드", "youtube_community": "유튜브 커뮤니티"}


# ---------- 저장 ----------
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

    detail 이 비어 있으면 기존 detail 을 그대로 둔다.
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


# ---------- main ----------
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
    source = f"{now.strftime('%Y-%m-%d %H:%M')} 수동 실측(플랫폼 화면 확인)"

    rows = []
    for platform, label in SNS_LABELS.items():
        value = arg_int(argv, "--" + platform.replace("_", "-"))
        if value is not None:
            rows.append({"platform": platform, "metric": "posts", "label": label,
                         "count": value, "source": source, "detail": {}})

    summary = {
        "captured_at": now.isoformat(timespec="seconds"),
        "sns_updated": {r["platform"]: r["count"] for r in rows},
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if not rows:
        print("SNS 게시 수 인자 없음 — 변경 없음 (등록 상품 수는 자체 허브 commerce_products 기준 자동 집계)")
        return 0
    if dry:
        print("[dry-run] 저장하지 않았습니다")
        return 0

    if os.environ.get("SUPABASE_PAT"):
        upsert_rows(rows, source)
    else:
        counts = {r["platform"]: {"count": r["count"], "source": source, "detail": r["detail"]} for r in rows}
        push_via_rpc(counts)

    after = read_counts()
    sns = after.get("sns") or {}
    print(f"saved · SNS 누적 {sns.get('total', '-')}건 "
          f"(인스타 {sns.get('instagram', '-')} · 스레드 {sns.get('threads', '-')} · "
          f"유튜브 커뮤니티 {sns.get('youtube_community', '-')})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
