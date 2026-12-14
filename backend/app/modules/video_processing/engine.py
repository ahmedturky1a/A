"""FFmpeg video processing engine.

Every operation is a plain function that takes input paths and writes an output path, runs a real
ffmpeg/ffprobe process, checks the result and raises ProcessingError with ffmpeg's own message on
failure. OPS is the registry the skills library and the orchestrator check against."""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from app.core.config import get_settings
from app.core.errors import ProcessingError

Path_ = str | Path


# ---------------------------------------------------------------- runner
def _bin(name: str) -> str:
    s = get_settings()
    return {"ffmpeg": s.ffmpeg_bin, "ffprobe": s.ffprobe_bin}[name]


def run(args: list[str], timeout: int | None = None) -> subprocess.CompletedProcess:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout or get_settings().ffmpeg_timeout_seconds)
    except FileNotFoundError as e:
        raise ProcessingError(f"{args[0]} is not installed", code="tool_missing") from e
    except subprocess.TimeoutExpired as e:
        raise ProcessingError("Processing took too long and was stopped", code="processing_timeout") from e
    if p.returncode != 0:
        tail = "\n".join(p.stderr.strip().splitlines()[-12:])
        raise ProcessingError("ffmpeg failed", code="ffmpeg_error", details=tail)
    return p


def ffmpeg(*args: str, timeout: int | None = None) -> subprocess.CompletedProcess:
    return run([_bin("ffmpeg"), "-hide_banner", "-nostdin", "-y", "-loglevel", "error", *args], timeout)


def _out(path: Path_) -> str:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return str(path)


def _check_output(path: Path_) -> Path:
    p = Path(path)
    if not p.exists() or p.stat().st_size == 0:
        raise ProcessingError("ffmpeg produced no output", code="empty_output")
    return p


def available() -> dict[str, Any]:
    s = get_settings()
    out: dict[str, Any] = {"ffmpeg": bool(shutil.which(s.ffmpeg_bin)), "ffprobe": bool(shutil.which(s.ffprobe_bin)),
                           "blender": bool(shutil.which(s.blender_bin))}
    if out["ffmpeg"]:
        f = subprocess.run([s.ffmpeg_bin, "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        out["filters"] = {n: (f" {n} " in f) for n in ("ass", "drawtext", "vidstabdetect", "xfade", "flite", "lut3d",
                                                       "chromakey", "loudnorm", "minterpolate", "sidechaincompress")}
    return out


# ---------------------------------------------------------------- analysis
def probe(path: Path_) -> dict:
    p = run([_bin("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    data = json.loads(p.stdout or "{}")
    fmt = data.get("format") or {}
    if not data.get("streams"):
        raise ProcessingError("No media streams found", code="invalid_media")
    v = next((s for s in data["streams"] if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in data["streams"] if s.get("codec_type") == "audio"), None)

    def fps(st):
        try:
            n, d = (st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1").split("/")
            return round(int(n) / int(d), 3) if int(d) else None
        except (ValueError, ZeroDivisionError):
            return None

    dur = fmt.get("duration") or (v or a or {}).get("duration")
    out = {
        "format": fmt.get("format_name"), "duration": round(float(dur), 3) if dur not in (None, "N/A") else None,
        "size_bytes": int(fmt.get("size", 0) or 0), "bit_rate": int(fmt.get("bit_rate", 0) or 0) or None,
        "video": None, "audio": None,
    }
    if v:
        rot = 0
        for sd in v.get("side_data_list") or []:
            if "rotation" in sd:
                rot = int(sd["rotation"])
        out["video"] = {"codec": v.get("codec_name"), "width": v.get("width"), "height": v.get("height"), "fps": fps(v),
                        "pix_fmt": v.get("pix_fmt"), "rotation": rot, "frames": int(v["nb_frames"]) if v.get("nb_frames", "").isdigit() else None}
    if a:
        out["audio"] = {"codec": a.get("codec_name"), "sample_rate": int(a.get("sample_rate", 0) or 0),
                        "channels": a.get("channels")}
    return out


def _filter_log(path: Path_, vf: str | None = None, af: str | None = None, extra: list[str] | None = None) -> str:
    args = [_bin("ffmpeg"), "-hide_banner", "-nostdin", "-i", str(path)]
    if vf:
        args += ["-vf", vf]
    else:
        args += ["-vn"]
    if af:
        args += ["-af", af]
    elif vf:
        args += ["-an"]
    args += (extra or []) + ["-f", "null", "-"]
    p = subprocess.run(args, capture_output=True, text=True, timeout=get_settings().ffmpeg_timeout_seconds)
    if p.returncode != 0:
        raise ProcessingError("analysis failed", code="ffmpeg_error", details=p.stderr[-800:])
    return p.stderr


def detect_scenes(path: Path_, threshold: float = 0.3) -> list[float]:
    """Scene cut times in seconds (ffmpeg scene score)."""
    log = _filter_log(path, vf=f"select='gt(scene,{threshold})',showinfo")
    return [round(float(m), 3) for m in re.findall(r"pts_time:([0-9.]+)", log)]


def detect_silence(path: Path_, noise_db: float = -35, min_seconds: float = 0.6) -> list[tuple[float, float]]:
    log = _filter_log(path, af=f"silencedetect=noise={noise_db}dB:d={min_seconds}")
    starts = [float(x) for x in re.findall(r"silence_start: (-?[0-9.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", log)]
    dur = probe(path)["duration"] or 0
    return [(round(max(0, s), 3), round(ends[i] if i < len(ends) else dur, 3)) for i, s in enumerate(starts)]


def detect_black(path: Path_, min_seconds: float = 0.5) -> list[tuple[float, float]]:
    log = _filter_log(path, vf=f"blackdetect=d={min_seconds}:pix_th=0.10")
    return [(float(a), float(b)) for a, b in re.findall(r"black_start:([0-9.]+) black_end:([0-9.]+)", log)]


def detect_freeze(path: Path_, min_seconds: float = 2.0) -> list[float]:
    log = _filter_log(path, vf=f"freezedetect=n=-60dB:d={min_seconds}")
    return [float(x) for x in re.findall(r"freeze_start: ([0-9.]+)", log)]


def loudness(path: Path_) -> dict:
    """Integrated loudness (LUFS), true peak and range via EBU R128."""
    log = _filter_log(path, af="ebur128=peak=true")
    summary = log[log.rfind("Summary:"):] if "Summary:" in log else log
    def grab(label):
        m = re.search(label + r":\s+(-?[0-9.]+|-inf)", summary)
        return None if not m or m.group(1) == "-inf" else float(m.group(1))
    return {"integrated_lufs": grab("I"), "range_lu": grab("LRA"), "true_peak_dbfs": grab("Peak")}


def volume_stats(path: Path_) -> dict:
    log = _filter_log(path, af="volumedetect")
    mean = re.search(r"mean_volume: (-?[0-9.]+)", log)
    mx = re.search(r"max_volume: (-?[0-9.]+)", log)
    return {"mean_db": float(mean.group(1)) if mean else None, "max_db": float(mx.group(1)) if mx else None}


# ---------------------------------------------------------------- frames / audio
def extract_frame(path: Path_, at: float, out: Path_, width: int | None = None) -> Path:
    vf = ["-vf", f"scale={width}:-2"] if width else []
    ffmpeg("-ss", f"{at:.3f}", "-i", str(path), "-frames:v", "1", *vf, "-q:v", "3", _out(out))
    return _check_output(out)


def extract_frames(path: Path_, out_dir: Path_, every_seconds: float = 1.0, width: int = 480) -> list[Path]:
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    ffmpeg("-i", str(path), "-vf", f"fps=1/{every_seconds},scale={width}:-2", "-q:v", "4",
           str(Path(out_dir) / "frame_%05d.jpg"))
    return sorted(Path(out_dir).glob("frame_*.jpg"))


def thumbnail(path: Path_, out: Path_, width: int = 640) -> Path:
    ffmpeg("-i", str(path), "-vf", f"thumbnail=60,scale={width}:-2", "-frames:v", "1", _out(out))
    return _check_output(out)


def contact_sheet(path: Path_, out: Path_, cols: int = 4, rows: int = 3, width: int = 320) -> Path:
    dur = probe(path)["duration"] or 1
    n = cols * rows
    ffmpeg("-i", str(path), "-vf", f"fps={n}/{dur:.3f},scale={width}:-2,tile={cols}x{rows}", "-frames:v", "1", _out(out))
    return _check_output(out)


def extract_audio(path: Path_, out: Path_, sample_rate: int = 48000) -> Path:
    codec = ["-c:a", "pcm_s16le"] if str(out).endswith(".wav") else ["-c:a", "aac", "-b:a", "192k"]
    ffmpeg("-i", str(path), "-vn", "-ar", str(sample_rate), *codec, _out(out))
    return _check_output(out)


# ---------------------------------------------------------------- cutting
ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
AENC = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]


def trim(path: Path_, out: Path_, start: float, end: float, reencode: bool = True) -> Path:
    if end <= start:
        raise ProcessingError("Trim end must be after start", code="invalid_range")
    if reencode:
        ffmpeg("-ss", f"{start:.3f}", "-i", str(path), "-t", f"{end - start:.3f}", *ENC, *AENC, "-movflags", "+faststart", _out(out))
    else:
        ffmpeg("-ss", f"{start:.3f}", "-i", str(path), "-t", f"{end - start:.3f}", "-c", "copy", _out(out))
    return _check_output(out)


def has_audio(path: Path_) -> bool:
    return probe(path).get("audio") is not None


def _fit_filter(width: int, height: int, mode: str = "fit") -> str:
    if mode == "fill":
        return f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,format=yuv420p"
    return (f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:"
            f"color=black,setsar=1,format=yuv420p")


def _atempo_chain(factor: float) -> str:
    chain, f = [], factor
    while f > 2:
        chain.append("atempo=2.0"); f /= 2
    while f < 0.5:
        chain.append("atempo=0.5"); f /= 0.5
    chain.append(f"atempo={f:.4f}")
    return ",".join(chain)


def normalize(path: Path_, out: Path_, width: int, height: int, fps: int = 30, mode: str = "fit") -> Path:
    """Brings any clip to one size/fps/pixel format with a stereo 48k track (silent if missing), so clips can be joined."""
    if mode == "fill":
        vf = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
    else:
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
              f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black")
    vf += f",setsar=1,fps={fps},format=yuv420p"
    if has_audio(path):
        ffmpeg("-i", str(path), "-vf", vf, *ENC, *AENC, "-ac", "2", _out(out))
    else:
        ffmpeg("-i", str(path), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-vf", vf, "-shortest",
               "-map", "0:v", "-map", "1:a", *ENC, *AENC, _out(out))
    return _check_output(out)


def concat(paths: list[Path_], out: Path_, width: int = 1920, height: int = 1080, fps: int = 30) -> Path:
    if not paths:
        raise ProcessingError("Nothing to join", code="invalid_input")
    with tempfile.TemporaryDirectory() as td:
        normed = [normalize(p, Path(td) / f"n{i}.mp4", width, height, fps) for i, p in enumerate(paths)]
        lst = Path(td) / "list.txt"
        lst.write_text("".join(f"file '{p}'\n" for p in normed))
        ffmpeg("-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", _out(out))
    return _check_output(out)


def crossfade(a: Path_, b: Path_, out: Path_, duration: float = 0.5, transition: str = "fade",
              width: int = 1920, height: int = 1080, fps: int = 30) -> Path:
    with tempfile.TemporaryDirectory() as td:
        na, nb = normalize(a, Path(td) / "a.mp4", width, height, fps), normalize(b, Path(td) / "b.mp4", width, height, fps)
        da = probe(na)["duration"]
        off = max(0.0, da - duration)
        ffmpeg("-i", str(na), "-i", str(nb), "-filter_complex",
               f"[0:v][1:v]xfade=transition={transition}:duration={duration}:offset={off:.3f}[v];"
               f"[0:a][1:a]acrossfade=d={duration}[a]", "-map", "[v]", "-map", "[a]", *ENC, *AENC, _out(out))
    return _check_output(out)


def speed(path: Path_, out: Path_, factor: float) -> Path:
    if not 0.25 <= factor <= 4:
        raise ProcessingError("Speed must be between 0.25x and 4x", code="invalid_value")
    chain, f = [], factor
    while f > 2:
        chain.append("atempo=2.0"); f /= 2
    while f < 0.5:
        chain.append("atempo=0.5"); f /= 0.5
    chain.append(f"atempo={f:.4f}")
    if has_audio(path):
        ffmpeg("-i", str(path), "-filter_complex", f"[0:v]setpts=PTS/{factor}[v];[0:a]{','.join(chain)}[a]",
               "-map", "[v]", "-map", "[a]", *ENC, *AENC, _out(out))
    else:
        ffmpeg("-i", str(path), "-vf", f"setpts=PTS/{factor}", *ENC, _out(out))
    return _check_output(out)


def remove_silences(path: Path_, out: Path_, noise_db: float = -35, min_seconds: float = 0.6, pad: float = 0.12) -> Path:
    """Jump-cut editing: keeps only the spoken parts."""
    sil = detect_silence(path, noise_db, min_seconds)
    dur = probe(path)["duration"] or 0
    keep, cur = [], 0.0
    for s, e in sil:
        if s - cur > 0.05:
            keep.append((max(0, cur - pad if cur else 0), min(dur, s + pad)))
        cur = e
    if dur - cur > 0.05:
        keep.append((max(0, cur - pad), dur))
    if not keep:
        raise ProcessingError("The clip is silent throughout", code="nothing_to_keep")
    sel = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in keep)
    ffmpeg("-i", str(path), "-vf", f"select='{sel}',setpts=N/FRAME_RATE/TB", "-af", f"aselect='{sel}',asetpts=N/SR/TB",
           *ENC, *AENC, _out(out))
    return _check_output(out)


# ---------------------------------------------------------------- look
def frame_size(aspect: str, short_side: int = 1080) -> tuple[int, int]:
    """16:9 -> 1920x1080, 9:16 -> 1080x1920, 1:1 -> 1080x1080, 4:5 -> 1080x1350 (short side fixed)."""
    try:
        w_r, h_r = (int(x) for x in aspect.split(":"))
    except ValueError as e:
        raise ProcessingError(f"Bad aspect ratio {aspect}", code="invalid_value") from e
    even = lambda v: int(round(v / 2) * 2)
    if w_r >= h_r:
        return even(short_side * w_r / h_r), short_side
    return short_side, even(short_side * h_r / w_r)


def reframe(path: Path_, out: Path_, aspect: str, height: int = 1080, mode: str = "fill") -> Path:
    """Changes aspect ratio (16:9, 9:16, 1:1, 4:5); fill = centre crop, fit = blurred background."""
    W, H = frame_size(aspect, height)
    if mode == "fill":
        vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1"
        args = ["-vf", vf]
    else:
        args = ["-filter_complex",
                f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=20:2[bg];"
                f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v]",
                "-map", "[v]", "-map", "0:a?"]
    ffmpeg("-i", str(path), *args, *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


def color_adjust(path: Path_, out: Path_, brightness: float = 0.0, contrast: float = 1.0, saturation: float = 1.0,
                 gamma: float = 1.0, warmth: float = 0.0) -> Path:
    vf = f"eq=brightness={brightness}:contrast={contrast}:saturation={saturation}:gamma={gamma}"
    if warmth:
        vf += f",colorbalance=rs={warmth * 0.3:.3f}:bs={-warmth * 0.3:.3f}"
    ffmpeg("-i", str(path), "-vf", vf, *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


LOOKS = {
    "cinematic": "eq=contrast=1.12:saturation=0.9,colorbalance=rs=0.04:bs=0.06:rh=0.05:bh=-0.04,vignette=PI/5",
    "warm": "colorbalance=rs=0.08:gs=0.02:bs=-0.06,eq=saturation=1.08",
    "cool": "colorbalance=rs=-0.05:bs=0.08,eq=saturation=0.95",
    "vivid": "eq=contrast=1.08:saturation=1.3",
    "mono": "hue=s=0,eq=contrast=1.15",
    "clean_medical": "eq=brightness=0.03:contrast=1.04:saturation=0.92,colorbalance=bs=0.03",
    "vintage": "curves=preset=vintage,vignette=PI/4",
}


def apply_look(path: Path_, out: Path_, look: str) -> Path:
    if look not in LOOKS:
        raise ProcessingError(f"Unknown look {look}", code="invalid_value", details=sorted(LOOKS))
    ffmpeg("-i", str(path), "-vf", LOOKS[look], *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


def apply_lut(path: Path_, lut_cube: Path_, out: Path_) -> Path:
    ffmpeg("-i", str(path), "-vf", f"lut3d=file='{_esc(lut_cube)}'", *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


def stabilize(path: Path_, out: Path_, smoothing: int = 15) -> Path:
    with tempfile.TemporaryDirectory() as td:
        trf = Path(td) / "t.trf"
        ffmpeg("-i", str(path), "-vf", f"vidstabdetect=shakiness=6:result='{_esc(trf)}'", "-f", "null", "-")
        ffmpeg("-i", str(path), "-vf", f"vidstabtransform=smoothing={smoothing}:input='{_esc(trf)}',unsharp=5:5:0.6",
               *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


def denoise_video(path: Path_, out: Path_, strength: float = 4.0) -> Path:
    ffmpeg("-i", str(path), "-vf", f"hqdn3d={strength}:{strength}:{strength*1.5}:{strength*1.5}", *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


def sharpen(path: Path_, out: Path_, amount: float = 0.8) -> Path:
    ffmpeg("-i", str(path), "-vf", f"unsharp=5:5:{amount}", *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


def upscale(path: Path_, out: Path_, width: int, height: int) -> Path:
    """Lanczos upscale with light sharpening (not AI super-resolution; that is a provider job)."""
    ffmpeg("-i", str(path), "-vf", f"scale={width}:{height}:flags=lanczos,unsharp=3:3:0.5", *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


def interpolate_fps(path: Path_, out: Path_, fps: int = 60) -> Path:
    ffmpeg("-i", str(path), "-vf", f"minterpolate=fps={fps}:mi_mode=mci", *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


def chroma_key(fg: Path_, bg: Path_, out: Path_, color: str = "0x00FF00", similarity: float = 0.15, blend: float = 0.05) -> Path:
    info = probe(fg)["video"]
    W, H = info["width"], info["height"]
    ffmpeg("-i", str(bg), "-i", str(fg), "-filter_complex",
           f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}[bg];"
           f"[1:v]chromakey={color}:{similarity}:{blend}[fg];[bg][fg]overlay=shortest=1[v]",
           "-map", "[v]", "-map", "1:a?", *ENC, *AENC, _out(out))
    return _check_output(out)


def delogo(path: Path_, out: Path_, x: int, y: int, w: int, h: int) -> Path:
    """Blurs out a region (only for the customer's own watermark/footage)."""
    ffmpeg("-i", str(path), "-vf", f"delogo=x={x}:y={y}:w={w}:h={h}", *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


def blur_region(path: Path_, out: Path_, x: int, y: int, w: int, h: int, start: float = 0, end: float | None = None) -> Path:
    """Privacy blur (e.g. a patient's face or a name on screen)."""
    en = f":enable='between(t,{start},{end})'" if end is not None else ""
    ffmpeg("-i", str(path), "-filter_complex",
           f"[0:v]crop={w}:{h}:{x}:{y},boxblur=20:3[b];[0:v][b]overlay={x}:{y}{en}[v]", "-map", "[v]", "-map", "0:a?",
           *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


def overlay_image(path: Path_, image: Path_, out: Path_, position: str = "top_right", scale_w: float = 0.12,
                  margin: float = 0.03, opacity: float = 1.0, start: float = 0, end: float | None = None) -> Path:
    """Logo / watermark / bug."""
    pos = {"top_right": ("W-w-{m}*W", "{m}*H"), "top_left": ("{m}*W", "{m}*H"),
           "bottom_right": ("W-w-{m}*W", "H-h-{m}*H"), "bottom_left": ("{m}*W", "H-h-{m}*H"),
           "center": ("(W-w)/2", "(H-h)/2")}
    if position not in pos:
        raise ProcessingError("Unknown position", code="invalid_value", details=list(pos))
    x, y = (s.format(m=margin) for s in pos[position])
    W = probe(path)["video"]["width"]
    en = f":enable='between(t,{start},{end})'" if end is not None else ""
    ffmpeg("-i", str(path), "-i", str(image), "-filter_complex",
           f"[1:v]scale={int(W * scale_w)}:-1,format=rgba,colorchannelmixer=aa={opacity}[lg];[0:v][lg]overlay={x}:{y}{en}[v]",
           "-map", "[v]", "-map", "0:a?", *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


# ---------------------------------------------------------------- text (ASS: correct Arabic shaping and RTL)
def _esc(p: Path_) -> str:
    return str(p).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _ass_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _ass_color(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.lstrip("#")
    if len(h) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", h):
        raise ProcessingError(f"Bad colour {hex_color}", code="invalid_value")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


@dataclass
class TextItem:
    text: str
    start: float
    end: float
    style: str = "title"  # title | subtitle | lower_third | caption | cta
    position: str | None = None  # top | center | bottom
    color: str = "#FFFFFF"
    outline_color: str = "#000000"
    box_color: str | None = None
    font: str | None = None
    size: int | None = None
    fade_ms: int = 250
    animation: str | None = None  # pop | slide_up | typewriter


def _is_rtl(text: str) -> bool:
    return any("\u0590" <= ch <= "\u08ff" or "\ufb1d" <= ch <= "\ufefc" for ch in text)


def build_ass(items: list[TextItem], width: int, height: int, font: str | None = None) -> str:
    font = font or get_settings().font_family
    base = height / 1080
    styles = {
        "title": (int(84 * base), 5, 0), "subtitle": (int(52 * base), 2, int(70 * base)),
        "lower_third": (int(46 * base), 1, int(120 * base)), "caption": (int(40 * base), 2, int(50 * base)),
        "cta": (int(64 * base), 5, 0),
    }
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}", "WrapStyle: 0",
        "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
    ]
    for name, (size, align, mv) in styles.items():
        for suffix, border_style, outline in (("", 1, max(2, int(3 * base))), ("_box", 3, max(6, int(14 * base)))):
            head.append(f"Style: {name}{suffix},{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,"
                        f"{border_style},{outline},{0 if suffix else max(1, int(2 * base))},{align},{int(60 * base)},"
                        f"{int(60 * base)},{mv},-1")
    head += ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    align_for = {"top": 8, "center": 5, "bottom": 2}
    lines = []
    for it in items:
        if it.end <= it.start:
            continue
        tags = [f"\\fad({it.fade_ms},{it.fade_ms})", f"\\c{_ass_color(it.color)}", f"\\3c{_ass_color(it.outline_color)}"]
        if it.position:
            tags.append(f"\\an{align_for.get(it.position, 2)}")
        elif it.style == "lower_third" and _is_rtl(it.text):
            tags.append("\\an3")  # Arabic lower thirds sit on the right
        if it.font:
            tags.append(f"\\fn{it.font}")
        if it.size:
            tags.append(f"\\fs{int(it.size * base)}")
        if it.box_color:
            tags += [f"\\3c{_ass_color(it.box_color, 0x30)}", f"\\4c{_ass_color(it.box_color, 0x30)}"]
        if it.animation == "pop":
            tags.append("\\fscx70\\fscy70\\t(0,200,\\fscx100\\fscy100)")
        elif it.animation == "slide_up":
            cy = {"top": int(150 * base), "center": height // 2}.get(it.position or "", height - int(160 * base))
            tags.append(f"\\move({width // 2},{cy + int(60 * base)},{width // 2},{cy},0,300)")
        text = it.text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", "\\N")
        if it.animation == "typewriter" and len(text) < 120:
            step = max(30, int((min(it.end - it.start, 2.0) * 1000) / max(1, len(text))))
            text = "".join(f"{{\\alpha&HFF&\\t({i * step},{i * step + 1},\\alpha&H00&)}}{ch}" for i, ch in enumerate(text))
        style = it.style + ("_box" if it.box_color else "")
        lines.append(f"Dialogue: 0,{_ass_time(it.start)},{_ass_time(it.end)},{style},,0,0,0,,{{{''.join(tags)}}}{text}")
    return "\n".join(head + lines) + "\n"


def burn_text(path: Path_, out: Path_, items: list[TextItem], font: str | None = None,
              fonts_dir: Path_ | None = None) -> Path:
    v = probe(path)["video"]
    with tempfile.TemporaryDirectory() as td:
        ass = Path(td) / "t.ass"
        ass.write_text(build_ass(items, v["width"], v["height"], font), encoding="utf-8")
        fd = f":fontsdir='{_esc(fonts_dir)}'" if fonts_dir else ""
        ffmpeg("-i", str(path), "-vf", f"ass='{_esc(ass)}'{fd}", *ENC, "-c:a", "copy", _out(out))
    return _check_output(out)


def write_srt(cues: list[tuple[float, float, str]], out: Path_) -> Path:
    def ts(t):
        ms = int(round(t * 1000)); h, ms = divmod(ms, 3600000); m, ms = divmod(ms, 60000); s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
    body = "\n".join(f"{i}\n{ts(a)} --> {ts(b)}\n{t}\n" for i, (a, b, t) in enumerate(cues, 1))
    Path(out).write_text(body, encoding="utf-8")
    return Path(out)


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    def t(s):
        h, m, rest = s.strip().replace(".", ",").split(":"); sec, ms = rest.split(",")
        return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000
    cues = []
    for block in re.split(r"\n\s*\n", text.strip().replace("\r", "")):
        ls = [x for x in block.split("\n") if x.strip()]
        idx = next((i for i, x in enumerate(ls) if "-->" in x), None)
        if idx is None:
            continue
        a, b = ls[idx].split("-->")
        cues.append((t(a), t(b), "\n".join(ls[idx + 1:])))
    return cues


def burn_subtitles(path: Path_, out: Path_, cues: list[tuple[float, float, str]], style: str = "subtitle",
                   color: str = "#FFFFFF", box_color: str | None = "#000000", font: str | None = None) -> Path:
    return burn_text(path, out, [TextItem(text=c, start=a, end=b, style=style, color=color, box_color=box_color, fade_ms=80)
                                 for a, b, c in cues], font=font)


def mux_soft_subtitles(path: Path_, srt: Path_, out: Path_, language: str = "ara") -> Path:
    ffmpeg("-i", str(path), "-i", str(srt), "-map", "0", "-map", "1", "-c", "copy", "-c:s", "mov_text",
           "-metadata:s:s:0", f"language={language}", _out(out))
    return _check_output(out)


# ---------------------------------------------------------------- generation (procedural, no AI provider needed)
def color_card(out: Path_, seconds: float, width: int, height: int, color: str = "#101828", fps: int = 30,
               gradient_to: str | None = None) -> Path:
    if gradient_to:
        src = (f"gradients=s={width}x{height}:c0={color}:c1={gradient_to}:x0=0:y0=0:x1={width}:y1={height}:d={seconds}:r={fps}:speed=0.008")
    else:
        src = f"color=c={color}:s={width}x{height}:d={seconds}:r={fps}"
    ffmpeg("-f", "lavfi", "-i", src, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{seconds:.3f}",
           *ENC, *AENC, "-shortest", _out(out))
    return _check_output(out)


def image_to_video(image: Path_, out: Path_, seconds: float, width: int, height: int, fps: int = 30,
                   motion: str = "zoom_in") -> Path:
    """Ken Burns move over a still image."""
    frames = max(1, int(seconds * fps))
    # linear moves over the whole clip, so short and long clips both show a visible push or pull
    z = {"zoom_in": f"1+0.15*on/{frames}", "zoom_out": f"1.15-0.15*on/{frames}",
         "pan_right": "1.15", "pan_left": "1.15", "none": "1.0"}.get(motion, f"1+0.15*on/{frames}")
    x = {"pan_right": f"(iw-iw/zoom)*on/{frames}", "pan_left": f"(iw-iw/zoom)*(1-on/{frames})"}.get(motion, "iw/2-(iw/zoom/2)")
    vf = (f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,crop={width * 2}:{height * 2},"
          f"zoompan=z='{z}':x='{x}':y='ih/2-(ih/zoom/2)':d={frames}:s={width}x{height}:fps={fps},format=yuv420p")
    ffmpeg("-loop", "1", "-i", str(image), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-vf", vf,
           "-t", f"{seconds:.3f}", *ENC, *AENC, "-shortest", _out(out))
    return _check_output(out)


def tts_flite(text: str, out: Path_, voice: str = "slt") -> Path:
    """Offline English speech for drafts and tests. Arabic speech needs a provider (e.g. ElevenLabs)."""
    with tempfile.TemporaryDirectory() as td:
        tf = Path(td) / "t.txt"
        tf.write_text(text)
        ffmpeg("-f", "lavfi", "-i", f"flite=textfile='{_esc(tf)}':voice={voice}", "-ar", "48000", "-ac", "2",
               *(["-c:a", "pcm_s16le"] if str(out).endswith(".wav") else AENC), _out(out))
    return _check_output(out)


SCALES = {"major": [0, 2, 4, 5, 7, 9, 11], "minor": [0, 2, 3, 5, 7, 8, 10]}


def procedural_music(out: Path_, seconds: float, mood: str = "calm", bpm: int = 90, seed: int = 7) -> Path:
    """Royalty-free draft bed: chord pads, bass and a soft pulse, synthesised locally (numpy) then
    finished with ffmpeg. Real scores come from a music provider."""
    import wave

    import numpy as np

    rng = np.random.default_rng(seed)
    sr = 44100
    root = {"calm": 57, "uplifting": 60, "corporate": 62, "dramatic": 50, "energetic": 64, "medical": 60}.get(mood, 57)
    scale = SCALES["minor" if mood in ("dramatic", "calm") else "major"]
    prog = [[0, 2, 4], [5, 0, 2], [3, 5, 0], [4, 6, 1]] if mood != "dramatic" else [[0, 2, 4], [5, 0, 2], [6, 1, 3], [4, 6, 1]]
    bar = 4 * 60 / bpm
    n = int(seconds * sr)
    t = np.arange(n) / sr
    y = np.zeros(n)
    hz = lambda midi: 440 * 2 ** ((midi - 69) / 12)
    for i in range(int(math.ceil(seconds / bar))):
        s0, s1 = int(i * bar * sr), min(n, int((i + 1) * bar * sr))
        if s0 >= n:
            break
        seg = t[s0:s1] - t[s0]
        env = np.minimum(1, seg * 3) * np.minimum(1, (bar - seg) * 4)
        chord = prog[i % len(prog)]
        for deg in chord:
            f = hz(root + scale[deg % 7])
            detune = 1 + rng.uniform(-0.002, 0.002)
            y[s0:s1] += 0.10 * env * (np.sin(2 * np.pi * f * detune * seg) + 0.3 * np.sin(4 * np.pi * f * seg))
        y[s0:s1] += 0.12 * env * np.sin(2 * np.pi * hz(root - 12 + scale[chord[0] % 7]) * seg)
    beat = 60 / bpm
    if mood in ("uplifting", "corporate", "energetic"):
        ph = np.mod(t, beat)
        y += 0.06 * np.exp(-30 * ph) * np.sin(2 * np.pi * 60 * ph)
    y = y / max(1e-6, np.abs(y).max()) * 0.6
    pcm = (y * 32767).astype("<i2").tobytes()
    with tempfile.TemporaryDirectory() as td:
        raw = Path(td) / "raw.wav"
        with wave.open(str(raw), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(pcm)
        ffmpeg("-i", str(raw), "-af", f"aecho=0.8:0.5:60|140:0.25|0.15,lowpass=f=6000,afade=t=in:d=1,"
               f"afade=t=out:st={max(0, seconds - 2):.3f}:d=2,aresample=48000", "-t", f"{seconds:.3f}", "-ac", "2",
               *(["-c:a", "pcm_s16le"] if str(out).endswith(".wav") else AENC), _out(out))
    return _check_output(out)


# ---------------------------------------------------------------- audio
def denoise_audio(path: Path_, out: Path_, strength: int = 12) -> Path:
    vid = ["-c:v", "copy"] if probe(path).get("video") else []
    ffmpeg("-i", str(path), "-af", f"highpass=f=80,afftdn=nr={strength}:nf=-30", *vid, *AENC, _out(out))
    return _check_output(out)


def normalize_loudness(path: Path_, out: Path_, target_lufs: float = -14.0, true_peak: float = -1.0) -> Path:
    """Two-pass EBU R128 loudness normalisation (‑14 LUFS for social, ‑23 for broadcast)."""
    log = _filter_log(path, af=f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11:print_format=json")
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", log, re.S)
    vid = ["-c:v", "copy"] if probe(path).get("video") else []
    d = json.loads(m.group(0)) if m else None
    if d and (d["input_i"] in ("-inf", "inf") or float(d["input_i"]) < -70):
        ffmpeg("-i", str(path), *vid, "-c:a", "copy", _out(out))  # silent: nothing to normalise
        return _check_output(out)
    if d:
        af = (f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11:measured_I={d['input_i']}:measured_TP={d['input_tp']}:"
              f"measured_LRA={d['input_lra']}:measured_thresh={d['input_thresh']}:offset={d['target_offset']}:linear=true")
    else:
        af = f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11"
    ffmpeg("-i", str(path), "-af", af + ",aresample=48000", *vid, *AENC, _out(out))
    return _check_output(out)


def mix_audio(video: Path_, out: Path_, voice: Path_ | None = None, music: Path_ | None = None,
              music_db: float = -18.0, duck: bool = True, keep_original: bool = True, original_db: float = 0.0) -> Path:
    """Mixes voiceover and music under the video, ducking music while the voice speaks."""
    inputs = ["-i", str(video)]
    labels, fc, idx = [], [], 1
    dur = probe(video)["duration"]
    orig_has_audio = has_audio(video)
    if keep_original and orig_has_audio:
        fc.append(f"[0:a]volume={original_db}dB,aresample=48000[orig]"); labels.append("[orig]")
    vlabel = None
    if voice:
        inputs += ["-i", str(voice)]
        fc.append(f"[{idx}:a]aresample=48000,asplit=2[vo][vokey]"); vlabel = "[vo]"; labels.append("[vo]"); idx += 1
    if music:
        inputs += ["-stream_loop", "-1", "-i", str(music)]
        fc.append(f"[{idx}:a]aresample=48000,volume={music_db}dB,atrim=0:{dur:.3f}[mus]"); idx += 1
        if duck and vlabel:
            fc.append("[mus][vokey]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[musd]"); labels.append("[musd]")
        else:
            if vlabel:
                fc.append("[vokey]anullsink")
            labels.append("[mus]")
    elif vlabel:
        fc.append("[vokey]anullsink")
    if not labels:
        raise ProcessingError("No audio to mix", code="invalid_input")
    fc.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:dropout_transition=0:normalize=0,"
              f"alimiter=limit=0.95[aout]")
    ffmpeg(*inputs, "-filter_complex", ";".join(fc), "-map", "0:v", "-map", "[aout]", "-c:v", "copy", *AENC,
           "-t", f"{dur:.3f}", _out(out))
    return _check_output(out)


def replace_audio(video: Path_, audio: Path_, out: Path_) -> Path:
    ffmpeg("-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c:v", "copy", *AENC, "-shortest", _out(out))
    return _check_output(out)


# ---------------------------------------------------------------- export
EXPORT_PRESETS = {
    "youtube_1080p": {"w": 1920, "h": 1080, "crf": 18, "maxrate": "12M", "lufs": -14},
    "youtube_4k": {"w": 3840, "h": 2160, "crf": 18, "maxrate": "45M", "lufs": -14},
    "instagram_reel": {"w": 1080, "h": 1920, "crf": 20, "maxrate": "8M", "lufs": -14},
    "tiktok": {"w": 1080, "h": 1920, "crf": 20, "maxrate": "8M", "lufs": -14},
    "instagram_feed": {"w": 1080, "h": 1350, "crf": 20, "maxrate": "8M", "lufs": -14},
    "square": {"w": 1080, "h": 1080, "crf": 20, "maxrate": "8M", "lufs": -14},
    "broadcast_1080p": {"w": 1920, "h": 1080, "crf": 16, "maxrate": "25M", "lufs": -23},
    "web_720p": {"w": 1280, "h": 720, "crf": 23, "maxrate": "4M", "lufs": -16},
    "whatsapp": {"w": 720, "h": 1280, "crf": 26, "maxrate": "2M", "lufs": -16},
}


def export(path: Path_, out: Path_, preset: str = "youtube_1080p", fit: str = "fit", codec: str = "h264") -> Path:
    if preset not in EXPORT_PRESETS:
        raise ProcessingError("Unknown export preset", code="invalid_value", details=sorted(EXPORT_PRESETS))
    p = EXPORT_PRESETS[preset]
    W, H = p["w"], p["h"]
    if fit == "fill":
        vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    else:
        vf = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2"
    vcodec = ["-c:v", "libx265", "-tag:v", "hvc1"] if codec == "h265" else ["-c:v", "libx264", "-profile:v", "high"]
    has_a = has_audio(path)
    af = ["-af", f"loudnorm=I={p['lufs']}:TP=-1.5:LRA=11,aresample=48000"] if has_a else []
    ffmpeg("-i", str(path), "-vf", vf + ",setsar=1,format=yuv420p", *vcodec, "-preset", "medium", "-crf", str(p["crf"]),
           "-maxrate", p["maxrate"], "-bufsize", p["maxrate"], *(af + AENC if has_a else ["-an"]),
           "-movflags", "+faststart", _out(out))
    return _check_output(out)


def compress(path: Path_, out: Path_, target_mb: float) -> Path:
    dur = probe(path)["duration"] or 1
    total_kbps = target_mb * 8192 / dur
    v_kbps = max(150, int(total_kbps - 128))
    with tempfile.TemporaryDirectory() as td:
        log = str(Path(td) / "pass")
        ffmpeg("-i", str(path), "-c:v", "libx264", "-b:v", f"{v_kbps}k", "-pass", "1", "-passlogfile", log, "-an", "-f", "mp4", "/dev/null")
        ffmpeg("-i", str(path), "-c:v", "libx264", "-b:v", f"{v_kbps}k", "-pass", "2", "-passlogfile", log,
               "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", _out(out))
    return _check_output(out)


def transcode(path: Path_, out: Path_, fmt: str = "mp4") -> Path:
    codecs = {"mp4": ENC + AENC + ["-movflags", "+faststart"], "webm": ["-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "33", "-c:a", "libopus"],
              "mov": ["-c:v", "prores_ks", "-profile:v", "2", "-c:a", "pcm_s16le"], "gif": [], "mp3": ["-vn", "-c:a", "libmp3lame", "-q:a", "2"],
              "wav": ["-vn", "-c:a", "pcm_s16le"]}
    if fmt not in codecs:
        raise ProcessingError("Unsupported format", code="invalid_value", details=sorted(codecs))
    if fmt == "gif":
        ffmpeg("-i", str(path), "-vf", "fps=12,scale=480:-1:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse", _out(out))
    else:
        ffmpeg("-i", str(path), *codecs[fmt], _out(out))
    return _check_output(out)


def faststart(path: Path_, out: Path_) -> Path:
    ffmpeg("-i", str(path), "-c", "copy", "-movflags", "+faststart", _out(out))
    return _check_output(out)


# ---------------------------------------------------------------- registry
OPS: dict[str, Callable[..., Any]] = {
    "probe": probe, "detect_scenes": detect_scenes, "detect_silence": detect_silence, "detect_black": detect_black,
    "detect_freeze": detect_freeze, "loudness": loudness, "volume_stats": volume_stats,
    "extract_frame": extract_frame, "extract_frames": extract_frames, "thumbnail": thumbnail, "contact_sheet": contact_sheet,
    "extract_audio": extract_audio, "trim": trim, "normalize": normalize, "concat": concat, "crossfade": crossfade,
    "speed": speed, "remove_silences": remove_silences, "reframe": reframe, "color_adjust": color_adjust,
    "apply_look": apply_look, "apply_lut": apply_lut, "stabilize": stabilize, "denoise_video": denoise_video,
    "sharpen": sharpen, "upscale": upscale, "interpolate_fps": interpolate_fps, "chroma_key": chroma_key,
    "delogo": delogo, "blur_region": blur_region, "overlay_image": overlay_image, "burn_text": burn_text,
    "burn_subtitles": burn_subtitles, "write_srt": write_srt, "mux_soft_subtitles": mux_soft_subtitles,
    "color_card": color_card, "image_to_video": image_to_video, "tts_flite": tts_flite,
    "procedural_music": procedural_music, "denoise_audio": denoise_audio, "normalize_loudness": normalize_loudness,
    "mix_audio": mix_audio, "replace_audio": replace_audio, "export": export, "compress": compress,
    "transcode": transcode, "faststart": faststart,
}
