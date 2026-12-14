"""Creative QA Engine. Measurable checks run on the actual file with FFmpeg (never on Claude's opinion alone);
Claude adds a creative review from frames when it is connected. Safe problems are fixed automatically and
re-checked; everything is written into a report that is saved with the project version.

Never changes meaning: medical or factual text is only flagged, never rewritten here."""
from __future__ import annotations

import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.core.config import get_settings
from app.modules.video_processing import engine as E

ARABIC = re.compile(r"[؀-ۿ]")


@dataclass
class Check:
    id: str
    category: str            # technical | visual | audio | language | creative | compliance
    name: str
    status: str              # pass | warn | fail | skipped
    value: Any = None
    expected: Any = None
    blocking: bool = False   # a failed blocking check fails the job unless it can be fixed
    fix: str | None = None   # auto-fix id when one exists
    note: str = ""


@dataclass
class QASpec:
    width: int
    height: int
    fps: float
    duration: float
    target_lufs: float = -14.0
    expect_audio: bool = True
    expect_voice: bool = False
    texts: list[str] = field(default_factory=list)
    cues: list[tuple[float, float, str]] = field(default_factory=list)
    medical: bool = False
    font: str | None = None


def _decode_errors(path: Path) -> int:
    p = subprocess.run([get_settings().ffmpeg_bin, "-v", "error", "-nostdin", "-i", str(path), "-f", "null", "-"],
                       capture_output=True, text=True, timeout=get_settings().ffmpeg_timeout_seconds)
    return len([ln for ln in p.stderr.splitlines() if ln.strip()]) + (1 if p.returncode else 0)


def font_covers_arabic(font: str | None) -> bool:
    try:
        p = subprocess.run(["fc-list", ":lang=ar", "family"], capture_output=True, text=True, timeout=20)
    except FileNotFoundError:
        return False
    fam = (font or get_settings().font_family).lower()
    return any(fam in ln.lower() for ln in p.stdout.splitlines())


def technical(path: Path, spec: QASpec) -> list[Check]:
    out: list[Check] = []
    try:
        info = E.probe(path)
    except Exception as e:  # noqa: BLE001
        return [Check("integrity", "technical", "File opens", "fail", str(e)[:200], "readable", True)]
    v, a = info["video"] or {}, info["audio"]
    errs = _decode_errors(path)
    out.append(Check("integrity", "technical", "Decodes without errors", "pass" if errs == 0 else "fail", errs, 0, True))
    res_ok = v.get("width") == spec.width and v.get("height") == spec.height
    out.append(Check("resolution", "technical", "Resolution", "pass" if res_ok else "fail",
                     f"{v.get('width')}x{v.get('height')}", f"{spec.width}x{spec.height}", True, None if res_ok else "reframe"))
    fps_ok = v.get("fps") is not None and abs(v["fps"] - spec.fps) < 0.6
    out.append(Check("fps", "technical", "Frame rate", "pass" if fps_ok else "warn", v.get("fps"), spec.fps))
    d = info["duration"] or 0
    tol = max(0.6, spec.duration * 0.1)
    out.append(Check("duration", "technical", "Duration", "pass" if abs(d - spec.duration) <= tol else "fail",
                     d, spec.duration, True))
    codec_ok = v.get("codec") == "h264" and v.get("pix_fmt") == "yuv420p"
    out.append(Check("codec", "technical", "Codec h264 / yuv420p", "pass" if codec_ok else "warn",
                     f"{v.get('codec')}/{v.get('pix_fmt')}", "h264/yuv420p", False, None if codec_ok else "reencode"))
    br = info.get("bit_rate") or 0
    min_br = 0.9e6 if spec.height >= 1080 else 0.4e6
    out.append(Check("bitrate", "technical", "Bitrate", "pass" if br >= min_br else "warn", br, f">= {int(min_br)}"))
    if spec.expect_audio:
        out.append(Check("audio_present", "technical", "Audio track present", "pass" if a else "fail", bool(a), True, True))
    return out


def visual(path: Path, spec: QASpec) -> list[Check]:
    out = []
    black = E.detect_black(path, 0.5)
    inner = [(s, e) for s, e in black if s > 0.4 and e < spec.duration - 0.4]
    out.append(Check("black_frames", "visual", "No black gaps", "pass" if not inner else "fail",
                     [list(b) for b in inner], [], True))
    frozen = E.detect_freeze(path, 3.0)
    out.append(Check("frozen_frames", "visual", "No frozen picture > 3 s", "pass" if not frozen else "warn", frozen, []))
    # readability: longest line must fit the safe area (≈ 90 % width) at the default title size
    longest = max((len(ln) for t in spec.texts for ln in t.split("\n")), default=0)
    size = max(28, int(spec.height * 0.055))
    width_px = longest * size * 0.55
    out.append(Check("text_fits", "visual", "Text fits the safe area", "pass" if width_px <= spec.width * 0.9 else "warn",
                     round(width_px), f"<= {int(spec.width * 0.9)}"))
    return out


def audio(path: Path, spec: QASpec) -> list[Check]:
    if not spec.expect_audio or not E.has_audio(path):
        return []
    out = []
    ld = E.loudness(path)
    i, tp = ld["integrated_lufs"], ld["true_peak_dbfs"]
    if (i is None or i < -60) and not spec.expect_voice:
        # an intentionally silent cut (no music, no voice, silent footage): nothing to normalise
        return [Check("loudness", "audio", "Integrated loudness", "warn", i, spec.target_lufs, False, None,
                      "Soundtrack is silent")]
    ok = i is not None and abs(i - spec.target_lufs) <= 1.5
    out.append(Check("loudness", "audio", "Integrated loudness", "pass" if ok else "fail", i, spec.target_lufs, True,
                     None if ok else "loudnorm"))
    peak_ok = tp is not None and tp <= -0.5
    out.append(Check("true_peak", "audio", "True peak", "pass" if peak_ok else "fail", tp, "<= -1 dBTP", True,
                     None if peak_ok else "loudnorm"))
    vs = E.volume_stats(path)
    clip = vs["max_db"] is not None and vs["max_db"] >= -0.05
    out.append(Check("clipping", "audio", "No clipping", "fail" if clip else "pass", vs["max_db"], "< 0 dBFS", True,
                     "loudnorm" if clip else None))
    if spec.expect_voice:
        sil = [s for s in E.detect_silence(path, -45, 3.0) if s[0] > 0.5 and s[1] < spec.duration - 0.5]
        out.append(Check("dead_air", "audio", "No dead air > 3 s", "pass" if not sil else "warn", [list(s) for s in sil], []))
    return out


def language(spec: QASpec) -> list[Check]:
    out = []
    all_text = " ".join(spec.texts + [c[2] for c in spec.cues])
    if ARABIC.search(all_text):
        ok = font_covers_arabic(spec.font)
        out.append(Check("arabic_font", "language", "Font has Arabic glyphs", "pass" if ok else "fail",
                         spec.font or get_settings().font_family, "Arabic-capable font", True))
    bad = []
    for n, (s, e, t) in enumerate(spec.cues):
        if e - s < 0.7:
            bad.append(f"cue {n + 1} too short")
        if n and s < spec.cues[n - 1][1] - 0.01:
            bad.append(f"cue {n + 1} overlaps")
        if len(t) / max(0.1, e - s) > 22:
            bad.append(f"cue {n + 1} reads too fast")
    if spec.cues:
        out.append(Check("subtitle_timing", "language", "Subtitle timing", "pass" if not bad else "warn", bad, []))
    return out


def compliance(spec: QASpec) -> list[Check]:
    if not spec.medical:
        return []
    texts = " ".join(spec.texts + [c[2] for c in spec.cues])
    has = any(k in texts for k in ("استشر", "طبيب", "consult", "doctor", "Consult"))
    return [Check("medical_disclaimer", "compliance", "Medical disclaimer shown", "pass" if has else "fail", has, True,
                  True, None, "Added by the plan; never rewritten by QA")]


def creative_review(path: Path, spec: QASpec, review: Callable[[list[Path]], dict] | None, work: Path) -> list[Check]:
    if review is None:
        return [Check("creative", "creative", "Creative review by Claude", "skipped",
                      note="Claude is not connected; measurable checks still ran")]
    frames = E.extract_frames(path, work / "qa_frames", every_seconds=max(1.0, spec.duration / 8), width=640)[:8]
    try:
        r = review(frames)
    except Exception as e:  # noqa: BLE001 - a review failure must not fail the render
        return [Check("creative", "creative", "Creative review by Claude", "skipped", note=str(e)[:200])]
    return [Check("creative", "creative", "Creative review by Claude", "pass" if r.get("score", 0) >= 6 else "warn",
                  r.get("score"), ">= 6", False, None, r.get("summary", "")[:500])]


def run_checks(path: Path, spec: QASpec, review=None, work: Path | None = None) -> list[Check]:
    work = work or path.parent
    return (technical(path, spec) + visual(path, spec) + audio(path, spec) + language(spec) + compliance(spec)
            + creative_review(path, spec, review, work))


def auto_fix(path: Path, checks: list[Check], spec: QASpec, work: Path) -> tuple[Path, list[str]]:
    fixes = {c.fix for c in checks if c.status == "fail" and c.fix}
    actions, cur = [], path
    if "reframe" in fixes:
        nxt = work / "qa_fix_reframe.mp4"
        E.normalize(cur, nxt, spec.width, spec.height, int(round(spec.fps)), "fit")
        cur, _ = nxt, actions.append("resized to the target resolution")
    if "reencode" in fixes and "reframe" not in fixes:
        nxt = work / "qa_fix_codec.mp4"
        E.ffmpeg("-i", str(cur), *E.ENC, "-c:a", "copy", str(nxt))
        cur, _ = nxt, actions.append("re-encoded to h264/yuv420p")
    if "loudnorm" in fixes:
        nxt = work / "qa_fix_loudness.mp4"
        E.normalize_loudness(cur, nxt, spec.target_lufs, -1.0)
        cur, _ = nxt, actions.append(f"normalised loudness to {spec.target_lufs} LUFS")
    return cur, actions


def run_qa(path: Path, spec: QASpec, work: Path, review=None) -> tuple[Path, dict]:
    """Check → fix what is safe → re-check. Returns the (possibly fixed) file and the report."""
    first = run_checks(path, spec, review, work)
    final_path, actions = auto_fix(path, first, spec, work)
    second = run_checks(final_path, spec, None, work) if actions else first
    if actions:  # keep the creative review from the first pass
        second = [c for c in second if c.id != "creative"] + [c for c in first if c.id == "creative"]
    blocking = [c.id for c in second if c.status == "fail" and c.blocking]
    report = {"passed": not blocking, "blocking_failures": blocking, "fixes": actions,
              "first_pass": [asdict(c) for c in first], "checks": [asdict(c) for c in second],
              "summary": {s: sum(1 for c in second if c.status == s) for s in ("pass", "warn", "fail", "skipped")}}
    return final_path, report
