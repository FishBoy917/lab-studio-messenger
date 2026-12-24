# -*- coding: utf-8 -*-
"""selfcheck_nyun_motion.py — 눈깜빡 착시 응시 흔들림 고정(줌 모션 끔) 자체 점검 (2026-12-24)

DB·네트워크 없음. 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
① render_video 가 눈깜빡(nyunkkambbak)에만 --no-motion 을 붙인다(다른 채널은 --motion 그대로)
② 눈깜빡 script_json 에 motion=False, 다른 채널에는 motion=False 가 생기지 않는다
③ 마크 QM ⑦ 에 눈깜빡 정지 예외 노트가 실리고 다른 채널에는 안 실린다
④ _audit_prompt(눈깜빡)에 예외 노트가 들어가고 _audit_prompt(다른 채널)에는 없다
⑤ 조립기는 --motion 이 있어도 --no-motion 이면 zoompan 을 끄고, zoompan 은 if motion: 블록 안에만 있다
"""
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

fails = []
CHECKED = []


def check(name, ok, detail=""):
    CHECKED.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


import mw_a1_images as I  # noqa: E402
import mw_a1_producer as P  # noqa: E402
import mw_channel_config as C  # noqa: E402

NY = "nyunkkambbak"
NOTE_KEY = "⑦(item7_motion) 움직임:"
NOTE_HAS = "완전히 고정된 정지 화면"

# ---------------------------------------------------------------- ① ② render_video
TMP = Path(tempfile.mkdtemp(prefix="nyun_motion_sc_"))
_ORIG = (P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm)


class _Run:
    def __init__(self, cmd):
        self.cmd = cmd
        self.returncode = 0
        self.stdout = ""
        self.stderr = ""


def _sim_render(key):
    """render_video 를 가짜 subprocess 로 실행 → {'cmd': 보낸 명령, 'json': draft script_json}."""
    P.DRAFT_DIR = TMP / "01_draft"
    P.REVIEW_DIR = TMP / "02_review"
    P.DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    P.REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    I.ensure_scene_images = lambda *a, **k: []
    P._pick_bgm = lambda *a, **k: None
    seen = {}

    def _fake_run(cmd, **kw):
        seen["cmd"] = list(cmd)
        out = Path(cmd[cmd.index("--out") + 1])
        out.write_bytes(b"\x00")
        script = Path(cmd[cmd.index("--script") + 1])
        seen["json"] = json.loads(script.read_text(encoding="utf-8"))
        return _Run(cmd)

    P.subprocess.run = _fake_run
    script = {"title": "t", "scenes": [{"text": "a", "tts": "a"}, {"text": "b", "tts": "b"}, {"text": "c", "tts": "c"}]}
    conf = C.get_channel(key)
    P.render_video(script, conf, f"sc_{key}", conf["label"])
    return seen


try:
    _ny = _sim_render(NY)
    check("① 눈깜빡 render_video --no-motion", "--no-motion" in _ny["cmd"] and "--motion" in _ny["cmd"], str(_ny["cmd"][-4:]))
    check("② 눈깜빡 script_json motion=False", _ny["json"].get("motion") is False, str(_ny["json"].get("motion")))
    check("② 눈깜빡 script_json transition_sec=0.35", _ny["json"].get("transition_sec") == 0.35, str(_ny["json"].get("transition_sec")))
    for _key in ("vector", "lighthouse", "gakkeum", "comma", "commafinds"):
        _o = _sim_render(_key)
        check(f"① {_key} 모션 유지(--no-motion 없음)", "--no-motion" not in _o["cmd"], str(_o["cmd"][-3:]))
        check(f"② {_key} motion 키 없음", _o["json"].get("motion") is not False)
        check(f"② {_key} transition_sec 없음", _o["json"].get("transition_sec") is None)
finally:
    P.DRAFT_DIR, P.REVIEW_DIR, I.ensure_scene_images, P.subprocess.run, P._pick_bgm = _ORIG

# ---------------------------------------------------------------- ③ QM 노트
_ny_t = C.channel_audit_template(NY)
check("③ QM ⑦ 예외 노트(눈깜빡)", NOTE_KEY in _ny_t and NOTE_HAS in _ny_t and "item7_motion" in _ny_t)
check("③ QM 기본 ⑦ 문구 유지", "⑦ 움직임: 영상이 완전히 멈춘 정지 화면으로만" in _ny_t)
for _key in ("comma", "commafinds", "vector", "lighthouse", "gakkeum"):
    check(f"③ QM 다른 채널({_key})에 눈깜빡 예외 없음", NOTE_KEY not in C.channel_audit_template(_key))

# ---------------------------------------------------------------- ④ _audit_prompt
_job = {"topic": "t"}
_im = [{"source": "wikimedia", "credit": "c", "prompt": "p", "desc": "d", "match": "verified"}]
_script = {"title": "t", "scenes": [{"text": "t1", "tts": "tts1", "image_prompt": "ip1"},
                                    {"text": "t2", "tts": "tts2", "image_prompt": "ip2"},
                                    {"text": "t3", "tts": "tts3", "image_prompt": "ip3"}]}
_p_ny = P._audit_prompt(_job, C.get_channel(NY), _script, _im)
_p_vt = P._audit_prompt(_job, C.get_channel("vector"), _script, _im)
check("④ _audit_prompt 눈깜빡 예외 노트", NOTE_KEY in _p_ny and "item7_motion" in _p_ny)
check("④ _audit_prompt vector 예외 없음", NOTE_KEY not in _p_vt)

# ---------------------------------------------------------------- ⑤ 조립기 --no-motion
_sa = (HERE.parent / "scripts" / "shorts_assembler.py").read_text(encoding="utf-8")
check("⑤ 조립기 --motion and not --no-motion", "motion=(args.motion and not args.no_motion)" in _sa)
_bv = _sa[_sa.index("def build_video("):_sa.index("def write_srt(")]
check("⑤ zoompan 은 if motion: 블록 안", "if motion:" in _bv and _bv.index("if motion:") < _bv.index("zoompan=") < _bv.index("run([ff"))
check("⑤ 크로스디졸브 분기 — transition_sec·xfade·motion 아닐 때만", "transition_sec: float = 0.0" in _sa
      and "transition=p.transition_sec" in _sa and "if xf > 0 and not motion and len(scenes) > 1:" in _bv
      and "xfade=transition=fade:duration=" in _bv and "-c:v", "libx264" in _bv)

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(CHECKED)}/{len(CHECKED)}")
