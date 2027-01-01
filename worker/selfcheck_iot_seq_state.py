# -*- coding: utf-8 -*-
"""selfcheck_iot_seq_state.py — 관제실 `자주 쓰는 수동 제어`(기기 원클릭 순차 제어) 실시간 ON/OFF 상태 배지 자체 점검 (2027-01-01 · IS-1).

DB·네트워크·Node 없음 — js/iot.js·css/styles.css 정적 검사 + 상태 판정 산식 기대표(파이썬 재현)만 확인한다.
통과 → SELFCHECK OK N/N · exit 0, 실패 → FAIL · exit 1
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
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


iot = (ROOT / "js" / "iot.js").read_text(encoding="utf-8")
css = (ROOT / "css" / "styles.css").read_text(encoding="utf-8")
idx = (ROOT / "index.html").read_text(encoding="utf-8")

# ---------------------------------------------------------------- 1) 상태 배지 문구 (쉬운 한글만)
check("상태 문구 on = ● 켜짐", 'on: "● 켜짐"' in iot)
check("상태 문구 off = ○ 꺼짐", 'off: "○ 꺼짐"' in iot)
check("상태 문구 unknown = ? 상태 미확인", 'unknown: "? 상태 미확인"' in iot)
m = re.search(r'export const IOT_SEQ_STATE_TEXT = \{([^}]*)\};', iot)
check("상태 문구는 3종만 (내부 코드·모델명 없음)",
      bool(m) and len(re.findall(r'(?:^|[,{\s])(on|off|unknown):', m.group(1))) == 3
      and "SmartThings" not in m.group(1) and "tuya" not in m.group(1).lower()
      and "sub_fan" not in m.group(1) and "blanket" not in m.group(1))

# ---------------------------------------------------------------- 2) 기기 6종 상태 출처
seq_block = iot.split("export const IOT_DEVICE_SEQS = [")[1].split("];")[0]
check("IOT_DEVICE_SEQS 6종 키 순서 유지",
      re.findall(r'\{ key: "([a-z_]+)"', seq_block)
      == ["sub_fan", "main_fan", "heater", "room_light", "bath_fan", "blanket"],
      str(re.findall(r'\{ key: "([a-z_]+)"', seq_block)))
check("보조 선풍기 — 멀티탭 2-2", 'key: "sub_fan", label: "보조 선풍기", hint: "2-2 전원 → IR → 회전 4회", seat: "2-2"' in iot)
check("메인 선풍기 — 멀티탭 2-1", 'key: "main_fan", label: "메인 선풍기", hint: "2-1 전원 → IR → 회전", seat: "2-1"' in iot)
check("온풍기 — 플러그 온풍기", 'key: "heater", label: "온풍기", hint: "플러그 → IR 모드·풍량", plug: "온풍기"' in iot)
check("방 조명 — 멀티탭 2-4", 'key: "room_light", label: "방 조명", hint: "2-4 조명 · 끌 때 3-USB 리셋", seat: "2-4"' in iot)
check("화장실 선풍기 — 단방향 IR(출처 없음 → 상태 미확인)",
      'key: "bath_fan", label: "화장실 선풍기", hint: "헤이홈 IR" }' in iot)
check("전기장판 — 플러그 전기장판", 'key: "blanket", label: "전기장판", hint: "SmartThings 플러그", plug: "전기장판"' in iot)

# ---------------------------------------------------------------- 3) 판정 함수·렌더 흐름
check("iotDeviceState 정의", "export function iotDeviceState(dev, payload) {" in iot)
check("멀티탭 오프라인 줄은 건너뜀", 'if (!strip || strip.online === false) continue;' in iot)
check("플러그 응답 없음(ok=false)은 모름", 'if (!p || p.ok === false) return "unknown";' in iot)
check("스냅샷 없으면 전부 unknown", "if (!dev || !payload) return \"unknown\";" in iot)
check("타일 6장 재생성 잔존 가드 제거(매 갱신 상태 반영)",
      "if (!wrap || wrap.childElementCount) return;" not in iot
      and "if (!wrap.childElementCount) {" in iot)
check("타일 상단 줄 seq-top · 상태 배지 seq-state", 'top.className = "seq-top";' in iot and 'badge.className = "seq-state unknown";' in iot)
check("매 갱신마다 배지 문구·상태 갱신", "badge.textContent = IOT_SEQ_STATE_TEXT[st] || IOT_SEQ_STATE_TEXT.unknown;" in iot)
check("타일에 data-state 기록", "tile.dataset.state = st;" in iot)
check("현재 상태 버튼에 cur 클래스", 'btn.classList.toggle("cur", st !== "unknown" && ((st === "on" && isOn) || (st === "off" && !isOn)));' in iot)
check("버튼 문구는 켜기/끄기 그대로", 'btn.textContent = on ? "켜기" : "끄기";' in iot)
check("단방향 IR 안내 문구", "보내기만 하는 리모컨이라 켜짐·꺼짐을 확인할 수 없습니다" in iot)
check("기기 제어 명령(device_seq) 그대로", '"device_seq"' in iot and "export function toggleIotDevice(target, power)" in iot)

# ---------------------------------------------------------------- 4) CSS — 배지 3종 + 3D 버튼 + 다크
check("타일 켜짐 강조", '.seq-tile[data-state="on"] { border-color: #7cc99b; background: var(--on-bg); }' in css)
check("배지 on 선명한 초록", ".seq-state.on { color: #fff; border-color: #0f6a33; background: linear-gradient(180deg, #22a55b 0%, #15803d 100%);" in css)
check("배지 off 차분한 회색", ".seq-state.off { color: var(--muted); border-color: var(--field-line); background: var(--tint-2); }" in css)
check("배지 unknown 경고색", ".seq-state.unknown { color: var(--warn); border-color: var(--warn-line); background: var(--warn-soft); }" in css)
check("켜기 버튼 눌린 듯 활성 강조", ".seq-btn.on.cur:not(:disabled) { border-color: #0f6a33; background: linear-gradient(180deg, #22a55b 0%, #15803d 100%); color: #fff;" in css)
check("끄기 버튼 눌린 듯 회색 강조", ".seq-btn.off.cur:not(:disabled) { border-color: #7a879c; background: linear-gradient(180deg, #8a96aa 0%, #6f7c92 100%); color: #fff;" in css)
check("3D 입체 — 아래 베벨·눌림 이동", "box-shadow: 0 2px 0 #bfc9db, inset 0 1px 0 #fff;" in css
      and "transform: translateY(2px); box-shadow: 0 0 0 #bfc9db, inset 0 2px 4px rgba(16, 24, 40, .28);" in css)
check("꺼짐(비활성)은 납작한 흐린 상태", ".seq-tile .seq-btn:disabled { opacity: .45; box-shadow: none; transform: none;" in css)
check("다크 — 버튼 3D 토큰", '[data-theme="dark"] .seq-tile .seq-btn { border-color: #3a4a66; background: linear-gradient(180deg, #2a3854 0%, #1c2940 100%);' in css)
check("다크 — 켜기/끄기 현재 상태 버튼", '[data-theme="dark"] .seq-btn.on.cur:not(:disabled)' in css and '[data-theme="dark"] .seq-btn.off.cur:not(:disabled)' in css)
check("다크 — 배지 off/unknown 가독", '[data-theme="dark"] .seq-tile[data-state="on"] { border-color: #2f8a58;' in css
      and '[data-theme="dark"] .seq-state.off { color: #cbd6e8; border-color: #44546f; background: #26324a; }' in css)
check("옛 밋밋한 켜기/끄기 색 규칙 제거", ".seq-btn.on { border-color: var(--on-line); background: var(--on-bg); color: var(--on-ink); }" not in css)


# ---------------------------------------------------------------- 5) 판정 산식 재현 (실측 스냅샷 모양)
def iot_device_state(dev, payload):
    """js/iot.js 의 iotDeviceState 와 같은 규칙 (파이썬 재현)."""
    if not dev or not payload:
        return "unknown"
    if dev.get("seat"):
        for strip in payload.get("strips") or []:
            if not strip or strip.get("online") is False:
                continue
            for o in strip.get("outlets") or []:
                if o and o.get("seat") == dev["seat"]:
                    if o.get("on") is True:
                        return "on"
                    if o.get("on") is False:
                        return "off"
                    return "unknown"
        return "unknown"
    if dev.get("plug"):
        p = next((x for x in (payload.get("plugs") or []) if x and x.get("name") == dev["plug"]), None)
        if not p or p.get("ok") is False:
            return "unknown"
        if p.get("state") == "on" or p.get("state") is True:
            return "on"
        if p.get("state") == "off" or p.get("state") is False:
            return "off"
    return "unknown"


DEVS = [
    {"key": "sub_fan", "seat": "2-2"},
    {"key": "main_fan", "seat": "2-1"},
    {"key": "heater", "plug": "온풍기"},
    {"key": "room_light", "seat": "2-4"},
    {"key": "bath_fan"},
    {"key": "blanket", "plug": "전기장판"},
]

# 2027-01-01 20:28 KST 실측 스냅샷(전기장판 켜짐 직후) 그대로 — 2번 탭: 2-1 off · 2-2 on · 2-4 on
LIVE = {
    "strips": [
        {"strip": "2", "online": True, "outlets": [
            {"seat": "2-1", "name": "메인 선풍기", "on": False},
            {"seat": "2-2", "name": "보조선풍기", "on": True},
            {"seat": "2-4", "name": "조명", "on": True},
        ]},
    ],
    "plugs": [
        {"ok": True, "name": "온풍기", "state": "off", "power_w": 0},
        {"ok": True, "name": "전기장판", "state": "on", "power_w": 294.5},
        {"ok": True, "name": "화장실 환풍기", "state": "off", "power_w": 0},
    ],
}
LIVE_EXPECT = {"sub_fan": "on", "main_fan": "off", "heater": "off", "room_light": "on", "bath_fan": "unknown", "blanket": "on"}
got = {d["key"]: iot_device_state(d, LIVE) for d in DEVS}
check("실측 스냅샷 — 전기장판 ● 켜짐", got["blanket"] == "on", str(got))
check("실측 스냅샷 — 6종 판정 일치", got == LIVE_EXPECT, str(got))
check("화장실 선풍기(단방향 IR) — ? 상태 미확인", got["bath_fan"] == "unknown")
check("스냅샷 없음 — 전부 unknown", all(iot_device_state(d, None) == "unknown" for d in DEVS))
offline = {"strips": [{"strip": "2", "online": False, "outlets": [{"seat": "2-2", "on": True}]}],
           "plugs": LIVE["plugs"]}
check("멀티탭 읽기 실패 — 그 구는 unknown", iot_device_state(DEVS[0], offline) == "unknown")
check("멀티탭 읽기 실패 — 플러그는 그대로", iot_device_state(DEVS[5], offline) == "on")
no_resp = {"strips": LIVE["strips"], "plugs": [{"ok": False, "name": "전기장판", "state": "on"}]}
check("플러그 응답 없음 — unknown", iot_device_state(DEVS[5], no_resp) == "unknown")
no_plug = {"strips": LIVE["strips"], "plugs": []}
check("플러그 목록 비었을 때 — 그 기기만 unknown", iot_device_state(DEVS[2], no_plug) == "unknown"
      and iot_device_state(DEVS[3], no_plug) == "on")
null_on = {"strips": [{"strip": "2", "online": True, "outlets": [{"seat": "2-4", "on": None}]}], "plugs": []}
check("구 상태가 null — unknown", iot_device_state(DEVS[3], null_on) == "unknown")
bool_plug = {"strips": [], "plugs": [{"ok": True, "name": "전기장판", "state": True}]}
check("플러그 state 가 불리언이어도 판정", iot_device_state(DEVS[5], bool_plug) == "on")

# ---------------------------------------------------------------- 6) 화면 반영 연결고리 (기존 구조 유지)
check("iot-board 가 renderIotControls 호출", "renderIotControls();" in (ROOT / "js" / "iot-board.js").read_text(encoding="utf-8"))
check("renderIotControls 안 renderIotDeviceSeq 호출", "renderIotDeviceSeq();" in iot.split("export function renderIotControls()")[1])
check("index.html 에 seq-btns 컨테이너", 'id="seq-btns"' in idx)
check("iot.js?v= 캐시 태그는 그대로(소패치 — 상위 모듈 버프 없음)", "import './iot.js?v=4';" in (ROOT / "js" / "main.js").read_text(encoding="utf-8"))

if fails:
    print("FAIL ·", len(fails), "/", len(CHECKED))
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)} · exit 0")
