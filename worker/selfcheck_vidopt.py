# -*- coding: utf-8 -*-
"""selfcheck_vidopt.py — 채널 영상제작 로직 최적화 배치 1 (P1 + P2 + P6) 자체점검 · 2027-01-02 VIDOPT

DB·네트워크 없음(로컬 ffmpeg 만 사용). 통과 → SELFCHECK OK n/n · exit 0 / 실패 → FAIL · exit 1
① P1 _fit_next_pct — producer 재시도와 같은 공식 · (12,26.5,16,20)→56 · (-8,29.5,20,27)→4 · 클램프 하한 -20·상한 +70
② P1 조립기 main() — --fit-min 없으면 fit_rounds 0(기본 OFF 무변화) · fit 1회로 범위 진입 → rounds 1 · rate_final +56%+fit_log
   · 2회 다 안 되면 rounds 2 에서 멈춤 · 클램프로 값이 그대로면 중단 · 내레이션 없는 장면 재측정 유지
③ P1 producer — PRODUCE_FIT_RANGE=0(기본) → cmd 에 --fit-min 없음 · =1 → --fit-min/--fit-max 포함
   · _fit_from_stdout / _fit_of / _auto_fit_record(script_chars) · produce_video 로그·evidence(auto_fit) 배선 · 재렌더 백스톱 유지
④ P2 measure 단일 호출(ASSEMBLER_MEASURE_SINGLE=1) — 3씬(오디오2+무음1) fixture 로 기존 경로와 비교:
   장면별 길이 차 ≤ 0.05초 · 씬 시작 누적 차 ≤ 0.05초 · 무음 구간 존재 · 단일 경로에서 silence() 호출 0
   · OFF 면 기존 경로 그대로 · 단일 ffmpeg 실패 → 기존 경로 폴백
⑤ P6 audit inline — ≤ AUDIT_INLINE_MAX_MB → inline_data(video/mp4)·Files 업로드 0 · > 상한 → file_data(현행)
   · 총량 15MB 초과 → file_data · AUDIT_INLINE_MAX_MB=0 → file_data
   · AUDIT_DEADLINE_S=120 → 남은 시간 timeout · 10초 미만이면 모델 체인 중단
"""
import base64
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scripts")]
os.chdir(HERE)

import mw_a1_producer as P  # noqa: E402
import mw_channel_config as C  # noqa: E402
import shorts_assembler as sa  # noqa: E402

fails, checked = [], []


def check(name, ok, detail=""):
    checked.append(name)
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


# ====================================================================== ① _fit_next_pct
check("① (cur=12,total=26.5,lo=16,hi=20) → 56", sa._fit_next_pct(12, 26.5, 16, 20) == 56, str(sa._fit_next_pct(12, 26.5, 16, 20)))
check("① (cur=-8,total=29.5,lo=20,hi=27) → 4", sa._fit_next_pct(-8, 29.5, 20, 27) == 4, str(sa._fit_next_pct(-8, 29.5, 20, 27)))
check("① 상한 클램프 +70", sa._fit_next_pct(12, 100.0, 16, 20) == 70, str(sa._fit_next_pct(12, 100.0, 16, 20)))
check("① 하한 클램프 -20", sa._fit_next_pct(-20, 5.0, 16, 20) == -20, str(sa._fit_next_pct(-20, 5.0, 16, 20)))
check("① 짧은 쪽(총<lo)은 lo+1 목표 — (cur=-5,total=14,lo=16,hi=20) → -22 가 하한 클램프로 -20",
      sa._fit_next_pct(-5, 14.0, 16, 20) == -20 and int(round(0.95 * (14.0 / 17.0) * 100 - 100)) == -22,
      str(sa._fit_next_pct(-5, 14.0, 16, 20)))
# producer 와 같은 공식인지 소스 대조
_psrc = Path(P.__file__).read_text(encoding="utf-8")
check("① producer 재시도 공식 동일(round((1+rate/100)*(dur/tgt)*100-100) · max(-20,min(70)))",
      "int(round((1 + rate_pct / 100.0) * (duration / tgt) * 100 - 100))" in _psrc
      and "max(-20, min(70, new_pct))" in _psrc
      and "tgt = float(conf[\"max_s\"]) - 1.0" in _psrc)

# ====================================================================== ② 조립기 main() fit 루프
_td = Path(tempfile.mkdtemp(prefix="vidopt_sc_"))
_state = {"rate": "+12%"}
_fit_sim = {"total": 26.5}


def _fake_synth(scenes, voice, rate, volume, work, pitch=""):
    _state["rate"] = rate
    for i, sc in enumerate(scenes):
        if not sc.narration:
            continue
        sc.audio = work / f"tts_{i:02d}.mp3"
        sc.audio.write_bytes(b"x" * 2000)


def _fake_measure(scenes, pad, work, default_dur, tail=None):
    """길이 ∝ 1/(1+rate/100) — +12% 에서 26.5초인 대본."""
    pct = sa._rate_pct(_state["rate"])
    total = _fit_sim["total"] * 1.12 / (1 + pct / 100.0)
    n = len(scenes)
    t = 0.0
    for sc in scenes:
        sc.length = round(total / n, 3)
        sc.start = t
        t += sc.length


def _fake_build(p, scenes, work, out, *a, **k):
    Path(out).write_bytes(b"0" * 1000)


def _run_main(script_json, wname, extra_args):
    sp = _td / f"{wname}.json"
    sp.write_text(json.dumps(script_json, ensure_ascii=False), encoding="utf-8")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = sa.main(["--script", str(sp), "--out", str(_td / f"{wname}.mp4"),
                      "--workdir", str(_td / f"wd_{wname}")] + extra_args)
    lines = [ln for ln in buf.getvalue().splitlines() if ln.strip().startswith("{")]
    return rc, (json.loads(lines[-1]) if lines else {}), buf.getvalue()


_orig_sa = {k: getattr(sa, k) for k in ("synth", "measure", "render_frames", "build_video", "write_srt",
                                        "ffprobe_duration", "ffprobe_video_info", "need_tool", "pick_font")}
try:
    sa.synth = _fake_synth
    sa.measure = _fake_measure
    sa.render_frames = lambda *a, **k: None
    sa.build_video = _fake_build
    sa.write_srt = lambda *a, **k: None
    sa.ffprobe_duration = lambda p: 19.3
    sa.ffprobe_video_info = lambda p: {}
    sa.need_tool = lambda n: n
    sa.pick_font = lambda x: str(_td / "font.ttf")
    _script = {"title": "t", "voice": "ko-KR-SunHiNeural", "rate": "+12%",
               "scenes": [{"text": "가나다", "tts": "가나다"}, {"text": "라마", "tts": "라마"}]}

    _state["rate"] = "+12%"
    _rc, _s0, _ = _run_main(_script, "nofit", [])
    check("② --fit-min 없으면 fit_rounds 0 · rate_final = 원래 rate(기본 OFF 무변화)",
          _rc == 0 and _s0.get("fit_rounds") == 0 and _s0.get("fit_log") == [] and _s0.get("rate_final") == "+12%",
          str({k: _s0.get(k) for k in ("fit_rounds", "fit_log", "rate_final")}))

    _state["rate"] = "+12%"
    _rc, _s1, _out1 = _run_main(_script, "fit1", ["--fit-min", "16", "--fit-max", "20"])
    check("② fit 1회로 범위 진입 → fit_rounds 1 · rate_final +56% · fit_log[{round:1,total:26.5,rate:+56%}]",
          _rc == 0 and _s1.get("fit_rounds") == 1 and _s1.get("rate_final") == "+56%"
          and _s1.get("fit_log") == [{"round": 1, "total": 26.5, "rate": "+56%"}],
          str({k: _s1.get(k) for k in ("fit_rounds", "fit_log", "rate_final")}))
    check("② fit 로그 줄 출력(길이 자동맞춤 1/2 · 26.50초 → rate +56%)",
          "길이 자동맞춤 1/2" in _out1 and "rate +56%" in _out1, _out1[-200:])

    # 2회 모두 범위 밖이면 최대 2회에서 멈춘다(상한 +70 클램프)
    _state["rate"] = "+12%"
    _fit_sim["total"] = 26.5
    _orig_measure = sa.measure
    sa.measure = lambda scenes, pad, work, default_dur, tail=None: [setattr(sc, "length", 26.5) for sc in scenes]
    _script1 = dict(_script, scenes=[{"text": "가나다", "tts": "가나다"}])   # 1씬 = 총 26.5초 고정
    _rc, _s2, _ = _run_main(_script1, "fit2", ["--fit-min", "16", "--fit-max", "20"])
    sa.measure = _orig_measure
    check("② 2회 모두 범위 밖 → fit_rounds 2 에서 중단 · rate_final +70%(클램프)",
          _rc == 0 and _s2.get("fit_rounds") == 2 and _s2.get("rate_final") == "+70%"
          and [x["rate"] for x in _s2.get("fit_log", [])] == ["+56%", "+70%"],
          str({k: _s2.get(k) for k in ("fit_rounds", "fit_log", "rate_final")}))

    # 이미 클램프 상한(70)이라 더 조정이 안 되는 경우 → 0회로 중단
    _s70 = dict(_script, rate="+70%")
    _state["rate"] = "+70%"
    _fit_sim["total"] = 100.0          # +70% 에서도 65.9초(범위 밖) — 다음 값이 클램프로 70 그대로
    _rc, _s3, _ = _run_main(_s70, "fit70", ["--fit-min", "16", "--fit-max", "20"])
    _fit_sim["total"] = 26.5
    check("② new == cur(클램프 그대로) 면 중단 — fit_rounds 0 · rate_final +70%",
          _rc == 0 and _s3.get("fit_rounds") == 0 and _s3.get("rate_final") == "+70%",
          str({k: _s3.get(k) for k in ("fit_rounds", "rate_final")}))

    # 내레이션 없는(무음) 장면이 있어도 재측정 길이가 흔들리지 않는다
    _script_mix = dict(_script, scenes=[{"text": "가나다", "tts": "가나다"}, {"text": "무음컷", "tts": ""}])

    def _fake_measure_mix(scenes, pad, work, default_dur, tail=None):
        pct = sa._rate_pct(_state["rate"])
        total = 26.5 * 1.12 / (1 + pct / 100.0)
        if scenes[1].audio is not None:      # 무음 장면이 이전 measure 의 sil 파일을 물고 있으면 길이가 망가진다
            scenes[1].length = 99.0
        else:
            scenes[1].length = float(default_dur)
        scenes[0].length = round(total - 3.0, 3)
        t = 0.0
        for sc in scenes:
            sc.start = t
            t += sc.length

    sa.measure = _fake_measure_mix
    _state["rate"] = "+12%"
    _rc, _s4, _ = _run_main(_script_mix, "fitmix", ["--fit-min", "16", "--fit-max", "20"])
    sa.measure = _orig_measure
    check("② 내레이션 없는 장면은 재측정 전 상태를 비운다(_reset_measure_state) → 99초 오염 0 · fit_rounds 1",
          _rc == 0 and _s4.get("fit_rounds") == 1 and "sc.audio = None" in Path(sa.__file__).read_text(encoding="utf-8"),
          str({k: _s4.get(k) for k in ("fit_rounds", "rate_final")}))
finally:
    for k, v in _orig_sa.items():
        setattr(sa, k, v)

# ====================================================================== ③ producer P1 배선
_rsrc = Path(P.__file__).read_text(encoding="utf-8")
check("③ _fit_enabled 기본 OFF(PRODUCE_FIT_RANGE 없음/0)", (lambda: (
    os.environ.pop("PRODUCE_FIT_RANGE", None) or True) and P._fit_enabled() is False)())
with mock.patch.dict(os.environ, {"PRODUCE_FIT_RANGE": "1"}):
    check("③ PRODUCE_FIT_RANGE=1 → True", P._fit_enabled() is True)
with mock.patch.dict(os.environ, {"PRODUCE_FIT_RANGE": "0"}):
    check("③ PRODUCE_FIT_RANGE=0 → False", P._fit_enabled() is False)

_TMP_R = Path(tempfile.mkdtemp(prefix="vidopt_rv_"))
_ORIG_R = (P.DRAFT_DIR, P.REVIEW_DIR, P._pick_bgm, P.subprocess.run)
try:
    import mw_a1_images as _I
    _ORIG_I = _I.ensure_scene_images
    P.DRAFT_DIR = _TMP_R / "01_draft"
    P.REVIEW_DIR = _TMP_R / "02_review"
    P.DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    P.REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    _I.ensure_scene_images = lambda *a, **k: []
    P._pick_bgm = lambda *a, **k: None

    class _Run:
        def __init__(self, cmd):
            self.returncode = 0
            self.stderr = ""
            self.stdout = ("[1/5] x\n" + json.dumps({"ok": True, "rate_final": "+56%", "fit_rounds": 1,
                                                     "fit_log": [{"round": 1, "total": 26.5, "rate": "+56%"}]}) + "\n")

    _seen = {}

    def _fake_run(cmd, **kw):
        _seen["cmd"] = list(cmd)
        Path(cmd[cmd.index("--out") + 1]).write_bytes(b"\x00")
        return _Run(cmd)

    P.subprocess.run = _fake_run
    _conf = C.get_channel("comma")
    _sc_r = {"title": "t", "scenes": [{"text": "a", "tts": "a"}]}
    with mock.patch.dict(os.environ, {"PRODUCE_FIT_RANGE": "0"}):
        _r0 = P.render_video(_sc_r, _conf, "rv0", _conf["label"])
    check("③ PRODUCE_FIT_RANGE=0 → cmd 에 --fit-min/--fit-max 없음(종전과 동일)",
          "--fit-min" not in _seen["cmd"] and "--fit-max" not in _seen["cmd"], str(_seen["cmd"][-6:]))
    with mock.patch.dict(os.environ, {"PRODUCE_FIT_RANGE": "1"}):
        _r1 = P.render_video(_sc_r, _conf, "rv1", _conf["label"])
    _cm = _seen["cmd"]
    check("③ PRODUCE_FIT_RANGE=1 → cmd 에 --fit-min 16 · --fit-max 20 포함(채널 min_s/max_s)",
          "--fit-min" in _cm and _cm[_cm.index("--fit-min") + 1] == str(_conf["min_s"])
          and "--fit-max" in _cm and _cm[_cm.index("--fit-max") + 1] == str(_conf["max_s"]),
          str(_cm[-8:]))
    check("③ render_video 반환 3번째 값 = 조립기 JSON 의 fit 지표 dict(rounds 1 · +56%)",
          isinstance(_r1[2], dict) and _r1[2].get("rounds") == 1 and _r1[2].get("rate_final") == "+56%", str(_r1[2]))
    check("③ fit 없던 조립기 출력(키 없음)이면 rounds 0", P._fit_from_stdout("x\n{\"ok\": true}\n").get("rounds") == 0)
    check("③ stdout 에 JSON 없음 → rounds 0 · 예외 없음", P._fit_from_stdout("garbage\n").get("rounds") == 0)
finally:
    P.DRAFT_DIR, P.REVIEW_DIR, P._pick_bgm, P.subprocess.run = _ORIG_R
    _I.ensure_scene_images = _ORIG_I
    shutil.rmtree(_TMP_R, ignore_errors=True)

_fit_v = P._fit_from_stdout("noise\n" + json.dumps({"ok": True, "rate_final": "+56%", "fit_rounds": 1,
                                                    "fit_log": [{"round": 1, "total": 26.5, "rate": "+56%"}]}))
check("③ _fit_from_stdout — 마지막 JSON 줄에서 rounds/log/rate_final",
      _fit_v == {"rounds": 1, "log": [{"round": 1, "total": 26.5, "rate": "+56%"}], "rate_final": "+56%"}, str(_fit_v))
check("③ _fit_of({}) 목(mock) → rounds 0", P._fit_of({}).get("rounds") == 0)
check("③ _fit_of(str) → stdout 파싱", P._fit_of("{\"fit_rounds\": 2, \"fit_log\": [], \"rate_final\": \"+70%\"}").get("rounds") == 2)
_af = P._auto_fit_record({"rounds": 1, "log": [{"round": 1, "total": 26.5, "rate": "+56%"}], "rate_final": "+56%"},
                         19.3, "+12%", {"scenes": [{"tts": "가 나 다"}, {"text": "라마"}]})
check("③ _auto_fit_record — rounds·initial_sec 26.5·final_sec 19.3·final_rate +56%·script_chars 5(공백 제외)",
      _af == {"rounds": 1, "initial_sec": 26.5, "final_sec": 19.3, "final_rate": "+56%", "script_chars": 5}, str(_af))
_af0 = P._auto_fit_record({"rounds": 0, "log": [], "rate_final": "+12%"}, 18.4, "+12%", {"scenes": [{"tts": "가나다라마"}]})
check("③ _auto_fit_record(fit 0회) — initial_sec = duration · script_chars 기록은 유지",
      _af0["rounds"] == 0 and _af0["initial_sec"] == 18.4 and _af0["script_chars"] == 5, str(_af0))

import inspect  # noqa: E402
_pv = inspect.getsource(P.produce_video)
check("③ produce_video — 'A1 렌더 완료' 줄에 fit n회 rate 병기", "· fit {_fit1['rounds']}회 {_fit1['rate_final']}" in _pv
      and "bytes{_fit_tag}" in _pv)
check("③ produce_video — 'A1 자동 길이맞춤' 별도 로그(횟수·초기/최종 초·rate·글자수)",
      "A1 자동 길이맞춤 {video_id[:8]}" in _pv and "· 글자 {_fit_rec['script_chars']}" in _pv)
check("③ produce_video — 재렌더 루프(백스톱) 그대로 유지",
      "while (duration < conf[\"min_s\"] or duration > conf[\"max_s\"]) and retries < 2:" in _pv
      and "rate_override=f\"{rate_pct:+d}%\"" in _pv)
check("③ produce_video — 결과에 auto_fit 포함(성공·마크 불합격·빈 컷·이미지 0)", _pv.count("\"auto_fit\": _fit_rec") >= 4,
      str(_pv.count("\"auto_fit\": _fit_rec")))
check("③ schedule_runs.evidence.auto_fit — planned·shop23·run_production 경로에 반영",
      "\"auto_fit\": first.get(\"auto_fit\") or {}" in inspect.getsource(P._run_planned_production)
      and "\"auto_fit\": result.get(\"auto_fit\") or {}" in inspect.getsource(P.run_shop23_production)
      and inspect.getsource(P.run_production).count("\"auto_fit\": result.get(\"auto_fit\") or {}") == 2)

# ====================================================================== ④ P2 measure 단일 호출
def _mk_mp3(path: Path, dur: float) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
                    "-ar", "24000", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "48k", str(path)], check=True)


def _measure_scenes(mode: str):
    td = Path(tempfile.mkdtemp(prefix="vidopt_p2_"))
    wd = td / "wd"
    wd.mkdir()
    _mk_mp3(td / "tts_00.mp3", 1.9)
    _mk_mp3(td / "tts_01.mp3", 2.4)
    base = [sa.ffprobe_duration(td / "tts_00.mp3"), sa.ffprobe_duration(td / "tts_01.mp3")]
    scenes = [sa.Scene(text="a", tts="a"), sa.Scene(text="b", tts="b"), sa.Scene(text="무음컷", tts="")]
    scenes[0].audio = td / "tts_00.mp3"
    scenes[1].audio = td / "tts_01.mp3"
    env = os.environ.pop("ASSEMBLER_MEASURE_SINGLE", None)
    if mode == "single":
        os.environ["ASSEMBLER_MEASURE_SINGLE"] = "1"
    sil_calls = {"n": 0}
    _sil = sa.silence

    def _count_sil(*a, **k):
        sil_calls["n"] += 1
        return _sil(*a, **k)

    sa.silence = _count_sil
    try:
        sa.measure(scenes, 0.35, wd, 3.0)
    finally:
        sa.silence = _sil
        if env is not None:
            os.environ["ASSEMBLER_MEASURE_SINGLE"] = env
        else:
            os.environ.pop("ASSEMBLER_MEASURE_SINGLE", None)
    return td, wd, scenes, sil_calls["n"], base


_td_l, _wd_l, _sc_l, _nsil_l, _base_l = _measure_scenes("legacy")
_td_s, _wd_s, _sc_s, _nsil_s, _base_s = _measure_scenes("single")
try:
    dl = [sa.ffprobe_duration(sc.audio) for sc in _sc_l]
    ds = [sa.ffprobe_duration(sc.audio) for sc in _sc_s]
    diff_d = [abs(a - b) for a, b in zip(dl, ds)]
    check("④ 단일 vs 기존 — 장면별 오디오 길이 차 ≤ 0.05초", all(d <= 0.05 for d in diff_d),
          f"legacy={[round(x, 3) for x in dl]} single={[round(x, 3) for x in ds]} diff={[round(x, 3) for x in diff_d]}")
    diff_s = [abs(a.start - b.start) for a, b in zip(_sc_l, _sc_s)]
    check("④ 단일 vs 기존 — 씬 시작 누적(start) 차 ≤ 0.05초", all(d <= 0.05 for d in diff_s),
          f"{[round(x, 3) for x in diff_s]}")
    check("④ 길이(sc.length) 동일 — 오디오 장면 = tts 길이+0.35 · 무음 장면 = 3.0 (기존·단일 양쪽, ffmpeg Duration 2자리 반올림 허용 0.02)",
          all(abs(a.length - b.length) <= 0.02 for a, b in zip(_sc_l, _sc_s))
          and abs(_sc_s[0].length - (_base_s[0] + 0.35)) <= 0.02
          and abs(_sc_s[1].length - (_base_s[1] + 0.35)) <= 0.02
          and abs(_sc_s[2].length - 3.0) <= 0.001,
          f"base={[round(x, 3) for x in _base_s]} len={[round(x.length, 3) for x in _sc_s]}")
    check("④ 단일 경로는 silence() 호출 0 · 기존 경로는 3회(무음 채움 3장면)", _nsil_s == 0 and _nsil_l == 3,
          f"single={_nsil_s} legacy={_nsil_l}")
    check("④ 단일 경로 산출 파일 aud_00/aud_01/sil_02", _sc_s[0].audio.name == "aud_00.mp3"
          and _sc_s[1].audio.name == "aud_01.mp3" and _sc_s[2].audio.name == "sil_02.mp3",
          str([x.audio.name for x in _sc_s]))
    # 무음 구간 존재 — aud_00(오디오 1.9초 + 무음 0.35초) 꼬리에 무음이 실제로 들어 있다
    _r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(_sc_s[0].audio), "-af", "silencedetect=noise=-40dB:d=0.2",
                         "-f", "null", "-"], capture_output=True, text=True)
    _sil_seen = "silence_start" in _r.stderr
    check("④ 단일 경로 aud_00 에 무음 구간 존재(silencedetect)", _sil_seen, _r.stderr[-300:])
finally:
    shutil.rmtree(_td_l, ignore_errors=True)
    shutil.rmtree(_td_s, ignore_errors=True)

# 단일 경로는 ffprobe 7회 대신 ffmpeg 1회로 길이 읽기(_durations_multi) — 실패 시 ffprobe 폴백
_td_m = Path(tempfile.mkdtemp(prefix="vidopt_p2m_"))
try:
    _mk_mp3(_td_m / "tts_00.mp3", 1.9)
    _mk_mp3(_td_m / "tts_01.mp3", 2.4)
    _scm = [sa.Scene(text="a", tts="a"), sa.Scene(text="b", tts="b"), sa.Scene(text="무음", tts="")]
    _scm[0].audio = _td_m / "tts_00.mp3"
    _scm[1].audio = _td_m / "tts_01.mp3"
    _dm = sa._durations_multi(_scm)
    _ref = [sa.ffprobe_duration(_scm[0].audio), sa.ffprobe_duration(_scm[1].audio)]
    check("④ _durations_multi — ffmpeg 1회로 읽은 길이가 ffprobe 와 ≤ 0.02초 · 무음 장면 제외",
          set(_dm.keys()) == {0, 1} and all(abs(_dm[i] - _ref[i]) <= 0.02 for i in (0, 1)), f"{_dm} vs {_ref}")
finally:
    shutil.rmtree(_td_m, ignore_errors=True)

# 단일 ffmpeg 실패 → 기존 경로 폴백(부분 변경 없음)
_td_f = Path(tempfile.mkdtemp(prefix="vidopt_p2f_"))
try:
    _wdf = _td_f / "wd"
    _wdf.mkdir()
    _mk_mp3(_td_f / "tts_00.mp3", 1.9)
    _mk_mp3(_td_f / "tts_01.mp3", 2.4)
    _basef = [sa.ffprobe_duration(_td_f / "tts_00.mp3"), sa.ffprobe_duration(_td_f / "tts_01.mp3")]
    _scf = [sa.Scene(text="a", tts="a"), sa.Scene(text="b", tts="b")]
    _scf[0].audio = _td_f / "tts_00.mp3"
    _scf[1].audio = _td_f / "tts_01.mp3"
    _real_run = sa.subprocess.run
    _st = {"n": 0}

    def _flaky(cmd, **kw):
        if isinstance(cmd, list) and "-filter_complex" in cmd and _st["n"] == 0:
            _st["n"] += 1

            class _Bad:
                returncode = 1
                stderr = "boom"
                stdout = ""
            return _Bad()
        return _real_run(cmd, **kw)

    sa.subprocess.run = _flaky
    try:
        with mock.patch.dict(os.environ, {"ASSEMBLER_MEASURE_SINGLE": "1"}):
            sa.measure(_scf, 0.35, _wdf, 3.0)
    finally:
        sa.subprocess.run = _real_run
    check("④ 단일 호출 실패 → 기존 silence+concat 경로 폴백(길이 = tts+0.35 · 오디오 파일 ≤ 0.05초 오차)",
          _st["n"] == 1 and abs(_scf[0].length - (_basef[0] + 0.35)) <= 0.02
          and abs(_scf[1].length - (_basef[1] + 0.35)) <= 0.02
          and abs(sa.ffprobe_duration(_scf[0].audio) - _scf[0].length) <= 0.05,
          f"attempt={_st['n']} len={[round(s.length, 3) for s in _scf]} dur={[round(sa.ffprobe_duration(s.audio), 3) for s in _scf]} base={[round(x, 3) for x in _basef]}")
finally:
    shutil.rmtree(_td_f, ignore_errors=True)

# ====================================================================== ⑤ P6 audit inline + 120초 상한
class _Resp:
    def __init__(self, body, headers=None):
        self._b = body
        self.headers = headers or {}

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


_VERDICT = json.dumps({"overall": "pass", "summary": "ok", "items": {}, "fatal_defects": []})
_aud_calls = []


def _fake_urlopen(req, timeout=None):
    _aud_calls.append({"url": req.full_url, "timeout": timeout, "body": req.data or b""})
    u = req.full_url
    if "upload/v1beta/files" in u:
        return _Resp(b"", {"X-Goog-Upload-URL": "https://upload.example/up1"})
    if u == "https://upload.example/up1":
        return _Resp(json.dumps({"file": {"name": "files/abc", "uri": "https://gen.example/files/abc", "state": "ACTIVE"}}).encode())
    return _Resp(json.dumps({"candidates": [{"content": {"parts": [{"text": _VERDICT}]}}]}).encode())


_td_a = Path(tempfile.mkdtemp(prefix="vidopt_p6_"))
_ORIG_A = (P.urllib.request.urlopen, P._scene_still_b64)
try:
    _small = _td_a / "small.mp4"
    _small.write_bytes(b"\x00" * 200000)                      # 0.19MB
    _big = _td_a / "big.mp4"
    _big.write_bytes(b"\x00" * (9 * 1024 * 1024))             # 9MB > 8MB
    _huge = _td_a / "huge.mp4"
    _huge.write_bytes(b"\x00" * (12 * 1024 * 1024))           # 12MB ≤ 20MB 이지만 inline 총량 15MB 초과
    _conf_a = C.get_channel("vector")
    _job_a = {"topic": "t", "images_meta": [{"source": "wikimedia", "match": "verified", "path": str(_td_a / "x.jpg")}]}
    _scr_a = {"title": "t", "scenes": [{"text": "a", "tts": "a"}]}
    P.urllib.request.urlopen = _fake_urlopen
    P._scene_still_b64 = lambda p, max_side=720: "A" * 400

    def _aud(mp4, envx):
        _aud_calls.clear()
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k", **envx}, clear=False):
            v = P.audit_video(mp4, _job_a, _conf_a, _scr_a, 20.0)
        return v, list(_aud_calls)

    _v, _c = _aud(_small, {"AUDIT_INLINE_MAX_MB": "8", "AUDIT_DEADLINE_S": "0"})
    _body = json.loads(_c[0]["body"]) if _c else {}
    _p0 = (_body.get("contents") or [{}])[0].get("parts", [{}])[0]
    check("⑤ ≤8MB → 1회 generateContent · inline_data(video/mp4) · Files 업로드 호출 0",
          len(_c) == 1 and "generateContent" in _c[0]["url"] and _p0.get("inline_data", {}).get("mime_type") == "video/mp4"
          and bool(_p0.get("inline_data", {}).get("data")), str(list(_p0.keys())))
    check("⑤ inline 요청에 스틸·프롬프트도 그대로(parts ≥ 4: 영상 + 스틸2 + 프롬프트)", len(_body.get("contents", [{}])[0].get("parts", [])) >= 4
          and "file_data" not in json.dumps(_body)[:2000], str(len(_body.get("contents", [{}])[0].get("parts", []))))

    _v, _c = _aud(_big, {"AUDIT_INLINE_MAX_MB": "8", "AUDIT_DEADLINE_S": "0"})
    _body = json.loads(_c[-1]["body"]) if _c else {}
    _p0 = (_body.get("contents") or [{}])[0].get("parts", [{}])[0]
    check("⑤ >8MB → 현행 file_data 경로(Files 업로드 → file_uri)",
          any("upload/v1beta/files" in x["url"] for x in _c) and _p0.get("file_data", {}).get("mime_type") == "video/mp4"
          and _p0.get("file_data", {}).get("file_uri", "").endswith("/files/abc"), str(list(_p0.keys())))

    _v, _c = _aud(_small, {"AUDIT_INLINE_MAX_MB": "0", "AUDIT_DEADLINE_S": "0"})
    _p0 = json.loads(_c[-1]["body"])["contents"][0]["parts"][0]
    check("⑤ AUDIT_INLINE_MAX_MB=0(기본) → 작은 mp4 도 file_data(현행)", "file_data" in _p0 and len(_c) == 3, str(list(_p0.keys())))

    _v, _c = _aud(_huge, {"AUDIT_INLINE_MAX_MB": "20", "AUDIT_DEADLINE_S": "0"})
    _p0 = json.loads(_c[-1]["body"])["contents"][0]["parts"][0]
    check("⑤ 상한 이하여도 요청 총량 15MB 초과 → file_data", "file_data" in _p0 and P.AUDIT_INLINE_MAX_BYTES == 15 * 1024 * 1024,
          str(list(_p0.keys())))
finally:
    P.urllib.request.urlopen, P._scene_still_b64 = _ORIG_A
    shutil.rmtree(_td_a, ignore_errors=True)

# 120초 상한 — 가짜 시계로 응답 지연 모사
class _Clock:
    def __init__(self, step):
        self.t = 1000.0
        self.step = step

    def monotonic(self):
        v = self.t
        self.t += self.step
        return v


_td_d = Path(tempfile.mkdtemp(prefix="vidopt_p6d_"))
_ORIG_D = (P.urllib.request.urlopen, P._scene_still_b64)
try:
    _small = _td_d / "s.mp4"
    _small.write_bytes(b"\x00" * 1000)
    _conf_a = C.get_channel("vector")
    _job_a = {"topic": "t", "images_meta": [{"source": "wikimedia", "match": "verified", "path": str(_td_d / "x.jpg")}]}
    _scr_a = {"title": "t", "scenes": [{"text": "a", "tts": "a"}]}
    _scene_still = lambda p, max_side=720: "A" * 100

    def _slow(req, timeout=None):
        _aud_calls.append(timeout)
        raise TimeoutError("timed out")

    _aud_calls.clear()
    P.urllib.request.urlopen = _slow
    P._scene_still_b64 = _scene_still
    _err1 = ""
    with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k", "AUDIT_INLINE_MAX_MB": "8", "AUDIT_DEADLINE_S": "120"}, clear=False), \
         mock.patch.object(P, "time", _Clock(60.0)):
        try:
            P.audit_video(_small, _job_a, _conf_a, _scr_a, 20.0)
        except RuntimeError as e:
            _err1 = str(e)
    check("⑤ AUDIT_DEADLINE_S=120 — 남은 시간을 timeout 으로 넘기고(60) 10초 미만이면 두 번째 모델 전 중단",
          len(_aud_calls) == 1 and _aud_calls[0] == 60.0 and "상한" in _err1, f"calls={_aud_calls} err={_err1[-80:]}")

    _aud_calls.clear()
    with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k", "AUDIT_INLINE_MAX_MB": "8", "AUDIT_DEADLINE_S": "0"}, clear=False), \
         mock.patch.object(P, "time", _Clock(60.0)):
        try:
            P.audit_video(_small, _job_a, _conf_a, _scr_a, 20.0)
        except RuntimeError:
            pass
    check("⑤ AUDIT_DEADLINE_S=0(기본) → 현행 4모델 체인 모두 timeout 420",
          len(_aud_calls) == len(P.GEMINI_VIDEO_MODELS) and all(t == 420 for t in _aud_calls), str(_aud_calls))
finally:
    P.urllib.request.urlopen, P._scene_still_b64 = _ORIG_D
    shutil.rmtree(_td_d, ignore_errors=True)

# ====================================================================== ⑥ P3/P5/P4 (배치 2 · 기본 OFF)
# ⑥-1 P3 — 카드모션 프리셋(CARD3_PRESET) · fps(CARD3_FPS)
_sa_src = Path(sa.__file__).read_text(encoding="utf-8")
check("⑥ P3 card3_preset 기본(환경 미설정) = veryfast", sa.card3_preset() == "veryfast", sa.card3_preset())
with mock.patch.dict(os.environ, {"CARD3_PRESET": "superfast"}):
    check("⑥ P3 CARD3_PRESET=superfast → superfast", sa.card3_preset() == "superfast", sa.card3_preset())
with mock.patch.dict(os.environ, {"CARD3_PRESET": "bogus"}):
    check("⑥ P3 CARD3_PRESET 이상값 → veryfast", sa.card3_preset() == "veryfast", sa.card3_preset())
check("⑥ P3 build_video_motion 이 card3_preset() 결과를 -preset 으로 쓴다(하드코딩 아님)",
      "_preset = card3_preset()" in _sa_src and '"-preset", _preset' in _sa_src)
os.environ.pop("CARD3_FPS", None)
check("⑥ P3 _card3_fps 기본(미설정) = ''", P._card3_fps() == "")
with mock.patch.dict(os.environ, {"CARD3_FPS": "24"}):
    check("⑥ P3 _card3_fps 24 = '24'", P._card3_fps() == "24", P._card3_fps())
for _bad in ("abc", "5", "999", ""):
    with mock.patch.dict(os.environ, {"CARD3_FPS": _bad}):
        check(f"⑥ P3 _card3_fps({_bad!r}) = ''", P._card3_fps() == "", P._card3_fps())

_TMP_F = Path(tempfile.mkdtemp(prefix="vidopt_fps_"))
_ORIG_F = (P.DRAFT_DIR, P.REVIEW_DIR, P._pick_bgm, P.subprocess.run)
try:
    import mw_a1_images as _IF
    _ORIG_IF = (_IF.ensure_scene_images, _IF.card3_backdrop)
    P.DRAFT_DIR = _TMP_F / "01_draft"
    P.REVIEW_DIR = _TMP_F / "02_review"
    P.DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    P.REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    _IF.ensure_scene_images = lambda *a, **k: []
    _IF.card3_backdrop = lambda *a, **k: ""
    P._pick_bgm = lambda *a, **k: None

    class _RunF:
        returncode = 0
        stderr = ""
        stdout = ""

    _seenF = {}

    def _fake_runF(cmd, **kw):
        _seenF["cmd"] = list(cmd)
        Path(cmd[cmd.index("--out") + 1]).write_bytes(b"\x00")
        return _RunF()

    P.subprocess.run = _fake_runF
    _conf_lh = C.get_channel("lighthouse")
    _conf_cm = C.get_channel("comma")
    _sc_f = {"title": "t", "scenes": [{"text": "a", "tts": "a"}]}
    os.environ.pop("CARD3_FPS", None)
    with mock.patch.dict(os.environ, {"PRODUCE_FIT_RANGE": "0"}):
        P.render_video(_sc_f, _conf_lh, "fps0", _conf_lh["label"])
    check("⑥ P3 CARD3_FPS 미설정 → cmd 에 --fps 없음(현행 30 유지)", "--fps" not in _seenF["cmd"], str(_seenF["cmd"][-6:]))
    with mock.patch.dict(os.environ, {"CARD3_FPS": "24", "PRODUCE_FIT_RANGE": "0"}):
        P.render_video(_sc_f, _conf_lh, "fps24", _conf_lh["label"])
    _cf = _seenF["cmd"]
    check("⑥ P3 CARD3_FPS=24 → 카드모션 채널(등대지기) cmd 에 --fps 24",
          "--fps" in _cf and _cf[_cf.index("--fps") + 1] == "24", str(_cf[-8:]))
    with mock.patch.dict(os.environ, {"CARD3_FPS": "24", "PRODUCE_FIT_RANGE": "0"}):
        P.render_video(_sc_f, _conf_cm, "fps24c", _conf_cm["label"])
    check("⑥ P3 카드모션 아닌 채널(쉼표의자리)은 CARD3_FPS=24 여도 --fps 없음", "--fps" not in _seenF["cmd"])
finally:
    P.DRAFT_DIR, P.REVIEW_DIR, P._pick_bgm, P.subprocess.run = _ORIG_F
    _IF.ensure_scene_images, _IF.card3_backdrop = _ORIG_IF
    shutil.rmtree(_TMP_F, ignore_errors=True)

# ⑥-2 P5 — DB.q 429 재시도(DBQ_429_RETRY 기본 0)
import mw_core as _MC  # noqa: E402
import urllib.error as _UE  # noqa: E402


class _Resp429:
    def __init__(self, body):
        self._b = body

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


check("⑥ P5 DBQ_429_RETRY 기본(미설정) = 0 · '2' = 2 · '9' 상한 2 · 이상값 0",
      _MC.dbq_429_retry() == 0)
for _k, _v in (("1", 1), ("2", 2), ("9", 2), ("x", 0)):
    with mock.patch.dict(os.environ, {"DBQ_429_RETRY": _k}):
        check(f"⑥ P5 dbq_429_retry({_k!r}) = {_v}", _MC.dbq_429_retry() == _v, str(_MC.dbq_429_retry()))
_calls429, _slept429 = [], []


def _fake_open_429(req, timeout=None):
    _calls429.append(1)
    if len(_calls429) <= 2:
        raise _UE.HTTPError("u", 429, "Too Many Requests", {}, None)
    return _Resp429(b'[{"ok": 1}]')


with mock.patch.object(_MC.urllib.request, "urlopen", _fake_open_429), \
        mock.patch.object(_MC.time, "sleep", lambda s: _slept429.append(s)), \
        mock.patch.dict(os.environ, {"DBQ_429_RETRY": "2"}):
    _out429 = _MC.DB("ref", "tok").q("select 1")
check("⑥ P5 DB.q 429 2회 후 200 → 성공(재시도 2 · 백오프 2초×2)",
      _out429 == [{"ok": 1}] and len(_calls429) == 3 and _slept429 == [2.0, 2.0], f"calls={len(_calls429)} slept={_slept429}")
_calls429.clear()
_slept429.clear()


def _always_429(req, timeout=None):
    _calls429.append(1)
    raise _UE.HTTPError("u", 429, "Too Many Requests", {}, None)


with mock.patch.object(_MC.urllib.request, "urlopen", _always_429), \
        mock.patch.object(_MC.time, "sleep", lambda s: _slept429.append(s)), \
        mock.patch.dict(os.environ, {"DBQ_429_RETRY": "2"}):
    try:
        _MC.DB("ref", "tok").q("select 1")
        _raised429 = None
    except Exception as _e:  # noqa: BLE001
        _raised429 = _e
check("⑥ P5 DB.q 3회 연속 429 → 3번 시도 뒤 raise(무한 재시도 0)",
      _raised429 is not None and len(_calls429) == 3, f"calls={len(_calls429)} err={_raised429}")
_calls429.clear()


def _fail500(req, timeout=None):
    _calls429.append(1)
    raise _UE.HTTPError("u", 500, "boom", {}, None)


with mock.patch.object(_MC.urllib.request, "urlopen", _fail500), \
        mock.patch.object(_MC.time, "sleep", lambda s: _slept429.append(s)), \
        mock.patch.dict(os.environ, {"DBQ_429_RETRY": "2"}):
    try:
        _MC.DB("ref", "tok").q("select 1")
        _raised500 = None
    except Exception as _e:  # noqa: BLE001
        _raised500 = _e
check("⑥ P5 DB.q 429 아님(500)은 재시도 0 · 바로 raise", _raised500 is not None and len(_calls429) == 1, str(len(_calls429)))
_calls429.clear()
with mock.patch.object(_MC.urllib.request, "urlopen", _always_429), \
        mock.patch.object(_MC.time, "sleep", lambda s: _slept429.append(s)):
    os.environ.pop("DBQ_429_RETRY", None)
    try:
        _MC.DB("ref", "tok").q("select 1")
        _raised0 = None
    except Exception as _e:  # noqa: BLE001
        _raised0 = _e
check("⑥ P5 DBQ_429_RETRY 미설정(0) → 429 도 재시도 없이 raise(현행 그대로)",
      _raised0 is not None and len(_calls429) == 1, str(len(_calls429)))

# ⑥-3 P4 — topic 재사용(영상+장면 해시) · IMAGE_STAGE_MAX_MIN
import mw_a1_images as I  # noqa: E402
check("⑥ P4 image_reuse_key 기본(미설정) = video", I.image_reuse_key() == "video")
with mock.patch.dict(os.environ, {"IMAGE_REUSE_KEY": "topic"}):
    check("⑥ P4 IMAGE_REUSE_KEY=topic", I.image_reuse_key() == "topic")
check("⑥ P4 image_stage_max_min 기본(미설정) = 0(OFF)", I.image_stage_max_min() == 0)
with mock.patch.dict(os.environ, {"IMAGE_STAGE_MAX_MIN": "10"}):
    check("⑥ P4 IMAGE_STAGE_MAX_MIN=10", I.image_stage_max_min() == 10)
check("⑥ P4 주제 폴더 해시 — 다른 주제는 다른 폴더", I._topic_reuse_dir({"key": "vector"}, "A") != I._topic_reuse_dir({"key": "vector"}, "B")
      and I._topic_reuse_dir({"key": "vector"}, "A").name.startswith("t_"))
check("⑥ P4 장면 해시 — 다른 장면 글이면 다른 해시",
      I._scene_hash({"key": "vector"}, "A", {"text": "x", "tts": "x"}, 0, "p")
      != I._scene_hash({"key": "vector"}, "A", {"text": "y", "tts": "y"}, 0, "p"))
check("⑥ P4 producer 가 image_stage_timeout 을 transient 로 처리한다(배선)",
      'getattr(error, "reason", "") == "image_stage_timeout"' in _psrc and '"fail_cause": cause' in _psrc)

_TMP_P4 = Path(tempfile.mkdtemp(prefix="vidopt_p4_"))
_ORIG_P4 = (I.ASSET_ROOT, I._from_commons, I._from_pollinations, I._from_pool, I.time)
try:
    from PIL import Image as _PILImage
    I.ASSET_ROOT = _TMP_P4
    _calls4 = []

    def _stub_commons(queries, out, **k):
        _calls4.append(str(out))
        _PILImage.new("RGB", (64, 96), (120, 140, 160)).save(str(out), "JPEG")
        return {"source": "commons", "credit": "테스트 사진"}

    I._from_commons = _stub_commons
    I._from_pollinations = lambda *a, **k: False
    I._from_pool = lambda *a, **k: None
    _conf4 = C.get_channel("vector")
    _sc4 = {"title": "벡터 주제", "scenes": [
        {"text": "첫 장면", "tts": "첫 장면"},
        {"text": "둘째 장면", "tts": "둘째 장면"},
        {"text": "셋째 장면", "tts": "셋째 장면"}]}
    _tp4 = "테스트 주제 상품"
    _tdir = I._topic_reuse_dir(_conf4, _tp4)
    _tdir.mkdir(parents=True, exist_ok=True)
    _p1, _p2, _p3 = (_tdir / f"scene_0{i}.jpg" for i in (1, 2, 3))
    for _p in (_p1, _p2, _p3):
        _PILImage.new("RGB", (64, 96), (10, 20, 30)).save(str(_p), "JPEG")
    _b1 = I.build_prompt(_sc4["scenes"][0], _conf4, _tp4, 0)
    _b2 = I.build_prompt(_sc4["scenes"][1], _conf4, _tp4, 1)
    _b3 = I.build_prompt(_sc4["scenes"][2], _conf4, _tp4, 2)
    _sha1 = I._scene_hash(_conf4, _tp4, _sc4["scenes"][0], 0, _b1)
    _sha2 = I._scene_hash(_conf4, _tp4, _sc4["scenes"][1], 1, _b2)
    _sha3 = I._scene_hash(_conf4, _tp4, _sc4["scenes"][2], 2, _b3)
    _manifest4 = [
        {"scene": 1, "path": str(_p1), "source": "commons", "match": "verified", "scene_sha": _sha1, "credit": "테스트1"},
        {"scene": 2, "path": str(_p2), "source": "commons", "match": "mismatch", "scene_sha": _sha2, "credit": "테스트2"},
        {"scene": 3, "path": str(_p3), "source": "commons", "match": "verified", "scene_sha": "deadbeefdeadbeef", "credit": "테스트3"},
    ]
    (_tdir / "images.json").write_text(json.dumps(_manifest4, ensure_ascii=False), encoding="utf-8")
    with mock.patch.dict(os.environ, {"IMAGE_REUSE_KEY": "topic"}):
        _res4 = I.ensure_scene_images(_sc4, _conf4, "vidp4", _tp4)
    check("⑥ P4 topic 재사용 — 검증 통과+해시 일치(1번)만 reused · 불일치(2)·해시 다른 검증(3)은 재생성",
          _res4[0].get("source") == "reused" and _res4[0].get("match") == "verified"
          and _res4[1].get("source") == "commons" and _res4[2].get("source") == "commons"
          and len(_calls4) == 2 and str(_p2) in _calls4 and str(_p3) in _calls4,
          f"src={[r.get('source') for r in _res4]} calls={_calls4}")
    check("⑥ P4 재생성 장면에는 현재 scene_sha 가 기록된다",
          _res4[1].get("scene_sha") == _sha2 and _res4[2].get("scene_sha") == _sha3
          and _res4[0].get("scene_sha") == _sha1)
    _calls4.clear()
    class _T4:
        def __init__(self, seq):
            self.seq, self.i = list(seq), 0

        def time(self):
            v = self.seq[min(self.i, len(self.seq) - 1)]
            self.i += 1
            return v

    with mock.patch.dict(os.environ, {"IMAGE_REUSE_KEY": "video", "IMAGE_STAGE_MAX_MIN": "10"}), \
            mock.patch.object(I, "time", _T4([0.0, 5.0, 700.0])):
        try:
            I.ensure_scene_images(_sc4, _conf4, "vidp4t", "타임아웃 주제")
            _raised4 = None
        except Exception as _e:  # noqa: BLE001
            _raised4 = _e
    check("⑥ P4 IMAGE_STAGE_MAX_MIN=10 — 10분 초과 시 다음 씬 전에 중단(ImageStageTimeout · reason=image_stage_timeout)",
          _raised4 is not None and type(_raised4).__name__ == "ImageStageTimeout"
          and getattr(_raised4, "reason", "") == "image_stage_timeout", repr(_raised4))
    _calls4.clear()
    with mock.patch.dict(os.environ, {"IMAGE_REUSE_KEY": "video", "IMAGE_STAGE_MAX_MIN": "0"}):
        _res4v = I.ensure_scene_images(_sc4, _conf4, "vidp4v", "타임아웃 주제")
    check("⑥ P4 기본(video·상한 0=OFF) → 영상 id 폴더에 현행대로 생성",
          len(_res4v) == 3 and len(_calls4) == 3
          and (_TMP_P4 / "vidp4v" / "images.json").exists())
finally:
    I.ASSET_ROOT, I._from_commons, I._from_pollinations, I._from_pool, I.time = _ORIG_P4
    shutil.rmtree(_TMP_P4, ignore_errors=True)

# ====================================================================== 결과
if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"SELFCHECK OK {len(checked)}/{len(checked)}")
