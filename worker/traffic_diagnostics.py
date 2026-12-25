#!/usr/bin/env python3
"""트래픽·클릭 집계 연동 점검 모듈 (traffic_diagnostics.py)

[파일 역할]
미니PC 환경에서 쿠팡·알리·SNS 클릭/트래픽 수치 수집 상태를 점검한다.
(2026-12-25 IP — 인포크 폐기로 인포크 클릭 카운터 점검 제거 · 등록 상품 수는 자체 허브 commerce_products 기준)

[주요 함수]
- check_channel_counts(): public.channel_counts 최신 집계 시각·수치 확인
- check_coupang_ali(): 쿠팡·알리 클릭 수 수집 상태 (API/스크래핑)
- check_sns_traffic(): 유튜브·인스타·스레드 트래픽 수집 파이프라인
- run_diagnostics(): 전체 점검 실행 → JSON 보고서

[연결 지점]
- messenger_worker.py 에서 import 해 주기적 점검 또는 수동 실행
- 결과는 state/traffic_diagnostics.json 에 저장 (관제실에서 조회)
- Supabase public.channel_counts / public.lab_deploy 테이블 참조

[실행]
python worker/traffic_diagnostics.py              # 전체 점검
python worker/traffic_diagnostics.py --channels   # channel_counts만
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

try:
    import messenger_worker as mw
except ImportError:
    mw = None

KST = timezone(timedelta(hours=9))
REPORT_PATH = BASE_DIR / "traffic_diagnostics.json"
UA = "lab-studio-traffic-diagnostics/1.0"


def log(level: str, message: str) -> None:
    """간단한 로그 출력 (messenger_worker 로그와 분리)."""
    stamp = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    print(f"{stamp} [{level}] {message}", flush=True)


def load_env() -> None:
    """환경변수 로드 (messenger_worker 와 같은 방식)."""
    if mw is not None and hasattr(mw, "load_env"):
        mw.load_env()
        return
    for path in (BASE_DIR / ".env", BASE_DIR.parent / ".env"):
        if not path.exists():
            continue
        try:
            for raw in path.read_text(encoding="utf-8-sig").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                if key.strip() and key.strip() not in os.environ:
                    os.environ[key.strip()] = value.strip().strip('"').strip("'")
        except OSError:
            continue


def make_db():
    """Supabase DB 연결 (messenger_worker 방식)."""
    load_env()
    token = os.environ.get("SUPABASE_PAT", "").strip()
    if not token:
        raise RuntimeError("SUPABASE_PAT 없음 (.env 확인)")
    ref = os.environ.get("LAB_REF", "odqxvjmllpmpbqgrdeyv").strip()
    if mw is not None:
        return mw.DB(ref, token)
    # 폴백 구현
    class SimpleDB:
        def __init__(self, ref: str, token: str):
            self.url = f"https://api.supabase.com/v1/projects/{ref}/database/query"
            self.token = token
        def q(self, sql: str):
            body = json.dumps({"query": sql}).encode()
            req = urllib.request.Request(self.url, data=body, method="POST")
            req.add_header("Authorization", "Bearer " + self.token)
            req.add_header("Content-Type", "application/json")
            req.add_header("User-Agent", UA)
            with urllib.request.urlopen(req, timeout=45) as resp:
                return json.loads(resp.read().decode("utf-8") or "null")
    return SimpleDB(ref, token)


def check_channel_counts() -> dict:
    """public.channel_counts 최신 집계 시각·수치 확인.
    
    쿠팡·알리·인스타·스레드·유튜브 커뮤니티 카운트가 정상 갱신되는지 점검.
    """
    result = {
        "ok": False,
        "checked_at": datetime.now(KST).isoformat(),
        "platforms": [],
        "last_update": "",
        "stale_threshold_hours": 24,
        "error": "",
    }
    
    try:
        db = make_db()
        rows = db.q("""
            select platform, count, updated_at::text as updated_at
            from public.channel_counts
            order by platform
        """)
        
        if not isinstance(rows, list) or not rows:
            result["error"] = "channel_counts 테이블 비어 있음"
            return result
        
        now = datetime.now(timezone.utc)
        for row in rows:
            platform = row.get("platform", "")
            count = row.get("count", 0)
            updated = row.get("updated_at", "")
            
            try:
                updated_dt = datetime.fromisoformat(updated.replace("Z", "+00:00"))
                age_hours = (now - updated_dt).total_seconds() / 3600
                stale = age_hours > result["stale_threshold_hours"]
            except (ValueError, AttributeError):
                age_hours = None
                stale = True
            
            result["platforms"].append({
                "platform": platform,
                "count": count,
                "updated_at": updated,
                "age_hours": round(age_hours, 1) if age_hours is not None else None,
                "stale": stale,
            })
        
        if result["platforms"]:
            result["ok"] = True
            latest = max((p["updated_at"] for p in result["platforms"]), default="")
            result["last_update"] = latest
        
    except Exception as error:
        result["error"] = f"channel_counts 조회 실패: {error}"
    
    return result


def check_coupang_ali() -> dict:
    """쿠팡·알리 클릭 수 수집 상태 점검.
    
    확인 사항:
    1. API 키 유효성
    2. 수집 스크립트 실행 여부 (크론/스케줄러)
    3. 응답 형식 변경
    4. 미니PC 로컬 환경 네트워크 접근
    """
    result = {
        "ok": False,
        "checked_at": datetime.now(KST).isoformat(),
        "coupang": {"status": "확인 필요", "error": ""},
        "aliexpress": {"status": "확인 필요", "error": ""},
        "collection_script": "확인 필요 — 크론/스케줄러 동작 여부",
        "error": "",
    }
    
    # 쿠팡 API 확인
    coupang_key = os.environ.get("COUPANG_API_KEY", "").strip()
    if not coupang_key:
        result["coupang"]["error"] = "COUPANG_API_KEY 환경변수 없음"
        result["coupang"]["status"] = "API 키 미설정"
    else:
        result["coupang"]["status"] = "API 키 설정됨 — 실제 호출 테스트 필요"
    
    # 알리 API 확인
    ali_key = os.environ.get("ALIEXPRESS_API_KEY", "").strip()
    if not ali_key:
        result["aliexpress"]["error"] = "ALIEXPRESS_API_KEY 환경변수 없음"
        result["aliexpress"]["status"] = "API 키 미설정"
    else:
        result["aliexpress"]["status"] = "API 키 설정됨 — 실제 호출 테스트 필요"
    
    # 수집 스크립트 존재 여부
    scripts_dir = BASE_DIR.parent / "scripts"
    traffic_script = scripts_dir / "collect_traffic.py"
    if traffic_script.exists():
        result["collection_script"] = f"스크립트 존재: {traffic_script}"
    else:
        result["collection_script"] = "collect_traffic.py 없음 — 수집 방식 확인 필요"
    
    result["ok"] = True
    return result


def check_sns_traffic() -> dict:
    """유튜브·인스타·스레드 트래픽 수집 파이프라인 점검.
    
    확인 사항:
    1. YouTube Data API 쿼터 상태
    2. Instagram/Threads 스크래핑 방식 (저빈도 브라우저)
    3. 수집 주기 및 마지막 성공 시각
    """
    result = {
        "ok": False,
        "checked_at": datetime.now(KST).isoformat(),
        "youtube": {"status": "확인 필요", "error": ""},
        "instagram": {"status": "확인 필요", "error": ""},
        "threads": {"status": "확인 필요", "error": ""},
        "error": "",
    }
    
    # YouTube API 확인
    yt_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not yt_key:
        result["youtube"]["error"] = "YOUTUBE_API_KEY 환경변수 없음"
        result["youtube"]["status"] = "API 키 미설정"
    else:
        result["youtube"]["status"] = "API 키 설정됨 — 쿼터 상태 확인 필요"
    
    # Instagram/Threads (스크래핑)
    result["instagram"]["status"] = "저빈도 브라우저 스크래핑 — 실행 로그 확인 필요"
    result["threads"]["status"] = "저빈도 브라우저 스크래핑 — 실행 로그 확인 필요"
    
    result["ok"] = True
    return result


def run_diagnostics(args) -> dict:
    """전체 점검 실행 → JSON 보고서."""
    report = {
        "generated_at": datetime.now(KST).isoformat(),
        "summary": "트래픽·클릭 집계 연동 점검 (미니PC 환경)",
        "issues": [],
        "checks": {},
    }
    
    if args.channels or args.all:
        log("INFO", "channel_counts 테이블 점검 중...")
        channels = check_channel_counts()
        report["checks"]["channel_counts"] = channels
        if not channels["ok"]:
            report["issues"].append(f"channel_counts: {channels.get('error', '점검 필요')}")
        else:
            stale = [p for p in channels["platforms"] if p.get("stale")]
            if stale:
                report["issues"].append(f"오래된 집계: {', '.join(p['platform'] for p in stale)}")
    
    if args.coupang_ali or args.all:
        log("INFO", "쿠팡·알리 클릭 수집 점검 중...")
        coupang_ali = check_coupang_ali()
        report["checks"]["coupang_ali"] = coupang_ali
    
    if args.sns or args.all:
        log("INFO", "SNS 트래픽 수집 점검 중...")
        sns = check_sns_traffic()
        report["checks"]["sns_traffic"] = sns
    
    if not report["issues"]:
        report["issues"].append("점검 항목에서 즉시 확인 가능한 문제 없음 — 실제 수집 로그 확인 필요")
    
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="트래픽·클릭 집계 연동 점검")
    parser.add_argument("--all", action="store_true", help="전체 점검 (기본값)")
    parser.add_argument("--channels", action="store_true", help="channel_counts만")
    parser.add_argument("--coupang-ali", action="store_true", help="쿠팡·알리만")
    parser.add_argument("--sns", action="store_true", help="SNS 트래픽만")
    parser.add_argument("--output", default=str(REPORT_PATH), help="보고서 저장 경로")
    args = parser.parse_args()
    
    if not any([args.channels, args.coupang_ali, args.sns]):
        args.all = True
    
    log("INFO", "트래픽·클릭 집계 연동 점검 시작")
    report = run_diagnostics(args)
    
    # 보고서 저장
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    log("INFO", f"보고서 저장: {output_path}")
    
    # 콘솔 출력
    print("\n" + "=" * 60)
    print("트래픽·클릭 집계 연동 점검 결과")
    print("=" * 60)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("=" * 60)
    
    if report["issues"]:
        print("\n[확인 필요 사항]")
        for idx, issue in enumerate(report["issues"], start=1):
            print(f"{idx}. {issue}")


if __name__ == "__main__":
    main()
