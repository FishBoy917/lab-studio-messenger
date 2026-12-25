# -*- coding: utf-8 -*-
"""selfcheck_channel_label_residue.py — 구 채널명 '가끔,상추'·'수경재배' 잔재 차단 자체 점검 (2026-12-25 · OHJ).

배경: 2026-12-24 '가끔,상추' → '오늘의 한 장'(생활 카드뉴스) 리뉴얼 뒤에도 관제실 화면·워커 문구에
      옛 이름·상추 페르소나가 남아 있었다(댓글 봇이 새 채널 영상에 상추 답글을 달 위험 포함).
      내부 채널 키 'gakkeum' 은 그대로 두고, 사람에게 보이는 이름·라벨·문구만 '오늘의 한 장' 으로 맞췄는지 검사한다.

검사
  1) 관제실 화면(js/*.js · *.html · hub-data.json): '가끔,상추'·'가끔상추' 0건
  2) 전문몰 허브(hub.html · js/hub.js · hub-data.json): '수경재배' 0건 (IoT 실기기 '식물장' 표기는 대상 아님)
  3) 화면 채널명 맵 7곳: gakkeum 이름 = '오늘의 한 장'
  4) 댓글 봇(mw_comment_bot.py): '상추'·'수경재배' 0건 · '생활 카드뉴스 채널(오늘의 한 장)' 프로필
  5) 워커 문구: 6채널 목록·채널 안내·트래픽 동기화에 '오늘의 한 장' 반영
  6) week.js shortTitle 괄호 보존 가드에 '검증' 포함(이슈(검증) 표기 유지)

DB·네트워크 없음 — 파일 읽기만. 통과 → SELFCHECK OK N/N · exit 0, 실패 → FAIL · exit 1
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def rd(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


ui_files = sorted((ROOT / "js").glob("*.js")) + sorted(ROOT.glob("*.html")) + [ROOT / "hub-data.json"]
old_ui = []
for p in ui_files:
    txt = p.read_text(encoding="utf-8")
    if "가끔,상추" in txt or "가끔상추" in txt:
        old_ui.append(p.relative_to(ROOT).as_posix())
check("관제실 화면(js/*.js · *.html · hub-data.json) '가끔,상추'·'가끔상추' 잔재 0", not old_ui, str(old_ui))

hub_files = ["hub.html", "js/hub.js", "hub-data.json"]
hydro = [f for f in hub_files if "수경재배" in rd(f)]
check("전문몰 허브 3파일 '수경재배' 잔재 0", not hydro, str(hydro))

wk = rd("js/week.js")
check("week.js CHANNELS gakkeum = 오늘의 한 장", "{ key: 'gakkeum', name: '오늘의 한 장', topicRequired: false }," in wk)
check("progress.js CHANNEL_NAMES gakkeum = 오늘의 한 장", "gakkeum: '오늘의 한 장'" in rd("js/progress.js"))
check("notify.js CHANNEL_NAMES gakkeum = 오늘의 한 장", "gakkeum:'오늘의 한 장'" in rd("js/notify.js"))
check("mp4-review.js CHANNEL_NAMES gakkeum = 오늘의 한 장", "gakkeum: '오늘의 한 장'" in rd("js/mp4-review.js"))
check("hub.js CHANNELS gakkeum = 오늘의 한 장", 'gakkeum: { name: "오늘의 한 장"' in rd("js/hub.js"))
hub_data = json.loads(rd("hub-data.json"))
check("hub-data.json channels.gakkeum.name = 오늘의 한 장", hub_data["channels"]["gakkeum"]["name"] == "오늘의 한 장")
check("hub-data.json gakkeum 상품 0건(수경재배 상품 삭제)", not [p for p in hub_data.get("products", []) if p.get("channel") == "gakkeum"])
check("hub.html meta 설명 = 오늘의 한 장", "오늘의 한 장 채널별 맞춤 상품만 모은 전문몰" in rd("hub.html"))

cb = rd("worker/mw_comment_bot.py")
check("댓글 봇 '상추' 잔재 0", "상추" not in cb)
check("댓글 봇 '수경재배' 잔재 0", "수경재배" not in cb)
check("댓글 봇 gakkeum 프로필 = 생활 카드뉴스 채널(오늘의 한 장)", "생활 카드뉴스 채널(오늘의 한 장)" in cb)

check("mw_channel_guidance gakkeum = 오늘의 한 장", '"gakkeum": "오늘의 한 장"' in rd("worker/mw_channel_guidance.py"))
for rel in ("worker/mw_config.py", "worker/mw_task_report.py", "worker/mw_routine_handlers.py"):
    check(f"{rel} 6채널 목록에 오늘의 한 장", "오늘의 한 장" in rd(rel) and "가끔,상추 2" not in rd(rel))
check("mw_a1_producer 폴백 채널명 = 오늘의 한 장", 'name, topic = "오늘의 한 장", text' in rd("worker/mw_a1_producer.py"))
sync_src = rd("scripts/sync_youtube_traffic.py")
check("sync_youtube_traffic gakkeum 이름·핸들 = 오늘의 한 장 · @오늘의_한장",
      '{"key": "gakkeum", "name": "오늘의 한 장", "handle": "@오늘의_한장"}' in sync_src)
check("week.js shortTitle 보존 가드에 검증 포함", "(?:홍보|\\d+차|검증)" in wk)
check("이슈(검증) 표기 유지 확인", "/\\((?:홍보|\\d+차|검증)\\)$/" in wk)

if fails:
    print("FAIL ·", len(fails), "/", len(CHECKED))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")

