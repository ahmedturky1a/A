"""Renders a Timeline to an MP4 with real ffmpeg passes:
1) every picture clip becomes a normalised segment (size, fps, audio), with its effects applied;
2) segments are joined in timeline order: stream copy where clips butt together, xfade/acrossfade at transitions,
   background colour in gaps;
3) overlays (logo, images, picture-in-picture) with fades and keyframed position;
4) text via ASS (correct Arabic shaping/RTL);
5) audio: clip sound + voice + music (ducked under the voice) + effects, then two-pass loudness normalisation."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Callable

from app.core.errors import ProcessingError
from app.modules.timeline.schemas import AudioClip, OverlayClip, TextClip, Timeline, VisualClip
from app.modules.video_processing import engine as E

Resolver = Callable[[str], Path]
Progress = Callable[[float, str], None]


def _noop(_f: float, _m: str) -> None:
    pass


def _apply_effects(src: Path, clip: VisualClip, work: Path) -> Path:
    cur = src
    for i, fx in enumerate(clip.effects):
        out = work / f"{clip.id}_fx{i}.mp4"
        p = fx.params
        if fx.type == "look":
            cur = E.apply_look(cur, out, p.get("name", "cinematic"))
        elif fx.type == "color":
            cur = E.color_adjust(cur, out, **{k: float(v) for k, v in p.items()
                                             if k in ("brightness", "contrast", "saturation", "gamma", "warmth")})
        elif fx.type == "stabilize":
            cur = E.stabilize(cur, out, int(p.get("smoothing", 15)))
        elif fx.type == "denoise":
            cur = E.denoise_video(cur, out, float(p.get("strength", 4)))
        elif fx.type == "sharpen":
            cur = E.sharpen(cur, out, float(p.get("amount", 0.8)))
        elif fx.type == "blur_region":
            cur = E.blur_region(cur, out, int(p["x"]), int(p["y"]), int(p["w"]), int(p["h"]),
                                float(p.get("start", 0)), p.get("end"))
        elif fx.type == "speed":
            pass  # speed is applied while cutting the source (see _segment)
    return cur


def _segment(clip: VisualClip, tl: Timeline, resolve: Resolver, work: Path, length: float) -> Path:
    """A normalised segment exactly `length` seconds long."""
    W, H, fps = tl.width, tl.height, tl.fps
    raw = work / f"{clip.id}_raw.mp4"
    if clip.type == "color":
        E.color_card(raw, length, W, H, clip.color, fps, clip.gradient_to)
    elif clip.type == "image":
        E.image_to_video(resolve(clip.asset_id), raw, length, W, H, fps, clip.motion)
    else:
        src = resolve(clip.asset_id)
        info = E.probe(src)
        if not info.get("video"):
            raise ProcessingError(f"clip {clip.id}: the asset has no picture", code="invalid_media")
        factor = next((float(fx.params.get("factor", 1)) for fx in clip.effects if fx.type == "speed"), 1.0)
        need = length * factor
        avail = (info["duration"] or 0) - clip.src_in
        if avail <= 0.05:
            raise ProcessingError(f"clip {clip.id}: src_in is past the end of the source", code="invalid_range")
        pad = max(0.0, need - avail)
        vf = E._fit_filter(W, H, clip.fit) + f",fps={fps}"
        if factor != 1:
            vf += f",setpts=PTS/{factor}"
        if pad:
            vf += f",tpad=stop_mode=clone:stop_duration={pad / factor + 0.1:.3f}"
        has_a = info.get("audio") is not None and not clip.mute
        args = ["-ss", f"{clip.src_in:.3f}", "-i", str(src)]
        if has_a:
            af = f"aresample=48000,volume={clip.volume_db}dB"
            if factor != 1:
                af += "," + E._atempo_chain(factor)
            af += ",apad"
            E.ffmpeg(*args, "-vf", vf, "-af", af, "-t", f"{length:.3f}", "-ac", "2", *E.ENC, *E.AENC, str(raw))
        else:
            E.ffmpeg(*args, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-vf", vf, "-map", "0:v", "-map", "1:a",
                     "-t", f"{length:.3f}", *E.ENC, *E.AENC, str(raw))
    seg = _apply_effects(raw, clip, work)
    return E._check_output(seg)


def _join_copy(parts: list[Path], out: Path) -> Path:
    if len(parts) == 1:
        return parts[0]
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{p}'\n" for p in parts))
    E.ffmpeg("-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out))
    return E._check_output(out)


def render_picture(tl: Timeline, resolve: Resolver, work: Path, total: float, progress: Progress) -> Path:
    W, H, fps = tl.width, tl.height, tl.fps
    tracks = tl.track("video")
    clips = sorted(tracks[0].clips, key=lambda c: c.start) if tracks else []
    if not clips:
        return E.color_card(work / "base.mp4", total, W, H, tl.background, fps)
    run: list[Path] = []      # segments that only need joining
    acc: Path | None = None   # rendered so far (starts at t=0)
    acc_end = 0.0
    n = 0

    def flush() -> None:
        nonlocal acc, run, n
        if not run:
            return
        joined = _join_copy(([acc] if acc else []) + run, work / f"acc{n}.mp4")
        n += 1
        acc, run = joined, []

    for i, c in enumerate(clips):
        progress(0.05 + 0.45 * i / len(clips), f"Preparing clip {i + 1} of {len(clips)}")
        tr = c.transition_in if (acc is not None or run) else None
        if c.start - acc_end > 0.02 and not tr:
            run.append(E.color_card(work / f"gap{i}.mp4", c.start - acc_end, W, H, tl.background, fps))
            acc_end = c.start
        if tr:
            # the incoming clip starts tr.duration before the previous one ends
            off = c.start
            seg = _segment(c, tl, resolve, work, c.duration)
            flush()
            prev_len = E.probe(acc)["duration"]
            if prev_len < off + tr.duration:
                padded = work / f"pad{i}.mp4"
                E.ffmpeg("-i", str(acc), "-vf", f"tpad=stop_mode=clone:stop_duration={off + tr.duration - prev_len + 0.05:.3f}",
                         "-af", "apad", "-t", f"{off + tr.duration:.3f}", *E.ENC, *E.AENC, str(padded))
                acc = padded
            elif prev_len > off + tr.duration + 0.02:
                cut = work / f"cut{i}.mp4"
                acc = E.trim(acc, cut, 0, off + tr.duration)
            x = work / f"x{i}.mp4"
            kind = "fade" if tr.type == "dissolve" else tr.type
            E.ffmpeg("-i", str(acc), "-i", str(seg), "-filter_complex",
                     f"[0:v][1:v]xfade=transition={kind}:duration={tr.duration}:offset={off:.3f},format=yuv420p[v];"
                     f"[0:a][1:a]acrossfade=d={tr.duration}[a]", "-map", "[v]", "-map", "[a]", *E.ENC, *E.AENC, str(x))
            acc = E._check_output(x)
            acc_end = c.start + c.duration
        else:
            length = c.duration if c.start >= acc_end - 0.02 else c.duration - (acc_end - c.start)
            run.append(_segment(c, tl, resolve, work, max(0.1, length)))
            acc_end = max(acc_end, c.start + c.duration)
    if total - acc_end > 0.02:
        run.append(E.color_card(work / "tail.mp4", total - acc_end, W, H, tl.background, fps))
    flush()
    return acc


def _kf_expr(kfs, start: float, scale: str, default: str) -> str:
    if not kfs:
        return default
    k = sorted(kfs, key=lambda x: x.t)
    T = f"(t-{start:.3f})"
    expr = f"{k[-1].value}*{scale}"
    for a, b in reversed(list(zip(k, k[1:]))):
        span = max(1e-3, b.t - a.t)
        lerp = f"({a.value}+({b.value}-{a.value})*({T}-{a.t})/{span})*{scale}"
        expr = f"if(lt({T},{b.t}),{lerp},{expr})"
    return f"if(lt({T},{k[0].t}),{k[0].value}*{scale},{expr})"


def render_overlays(base: Path, tl: Timeline, resolve: Resolver, work: Path) -> Path:
    clips = [c for t in tl.track("overlay") for c in t.clips]
    if not clips:
        return base
    W, H = tl.width, tl.height
    inputs, fc, last = ["-i", str(base)], [], "[0:v]"
    pos = {"top_right": ("W-w-{m}*W", "{m}*H"), "top_left": ("{m}*W", "{m}*H"), "bottom_right": ("W-w-{m}*W", "H-h-{m}*H"),
           "bottom_left": ("{m}*W", "H-h-{m}*H"), "center": ("(W-w)/2", "(H-h)/2"), "top": ("(W-w)/2", "{m}*H"),
           "bottom": ("(W-w)/2", "H-h-{m}*H")}
    for i, c in enumerate(clips, start=1):
        c: OverlayClip
        src = resolve(c.asset_id)
        info = E.probe(src)
        is_still = (info.get("duration") or 0) < 0.2 or (info.get("format") or "").startswith(("png", "image2", "jpeg", "webp"))
        inputs += (["-loop", "1", "-t", f"{c.duration:.3f}", "-i", str(src)] if is_still
                   else ["-t", f"{c.duration:.3f}", "-i", str(src)])
        f = min(c.fade, c.duration / 2)
        chain = f"[{i}:v]scale={int(W * c.scale) // 2 * 2}:-2,format=rgba,colorchannelmixer=aa={c.opacity}"
        if f > 0:
            chain += f",fade=t=in:st=0:d={f}:alpha=1,fade=t=out:st={c.duration - f:.3f}:d={f}:alpha=1"
        chain += f",setpts=PTS-STARTPTS+{c.start:.3f}/TB[o{i}]"
        x, y = (s.format(m=c.margin) for s in pos[c.position])
        x = _kf_expr(c.x_keyframes, c.start, "W", x)
        y = _kf_expr(c.y_keyframes, c.start, "H", y)
        fc.append(chain)
        fc.append(f"{last}[o{i}]overlay=x='{x}':y='{y}':eof_action=pass:"
                  f"enable='between(t,{c.start:.3f},{c.start + c.duration:.3f})'[v{i}]")
        last = f"[v{i}]"
    out = work / "overlays.mp4"
    E.ffmpeg(*inputs, "-filter_complex", ";".join(fc), "-map", last, "-map", "0:a", *E.ENC, "-c:a", "copy", str(out))
    return E._check_output(out)


def render_text(base: Path, tl: Timeline, work: Path) -> Path:
    clips: list[TextClip] = [c for t in tl.track("text") for c in t.clips]
    if not clips:
        return base
    items = [E.TextItem(text=c.text, start=c.start, end=c.start + c.duration, style=c.style, position=c.position,
                        color=c.color, outline_color=c.outline_color, box_color=c.box_color, font=c.font, size=c.size,
                        animation=c.animation) for c in clips]
    return E.burn_text(base, work / "text.mp4", items, font=tl.font)


def render_audio(base: Path, tl: Timeline, resolve: Resolver, work: Path, total: float) -> Path:
    clips: list[AudioClip] = [c for t in tl.track("audio") for c in t.clips]
    inputs = ["-i", str(base)]
    fc = ["[0:a]aresample=48000[a0]"]
    groups: dict[str, list[str]] = {"voice": [], "music": [], "sfx": []}
    for i, c in enumerate(clips, start=1):
        src = resolve(c.asset_id)
        if c.loop:
            inputs += ["-stream_loop", "-1"]
        inputs += ["-ss", f"{c.src_in:.3f}", "-i", str(src)]
        length = c.duration or max(0.1, total - c.start)
        chain = f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{length:.3f},asetpts=PTS-STARTPTS,volume={c.volume_db}dB"
        if c.fade_in:
            chain += f",afade=t=in:d={c.fade_in}"
        if c.fade_out:
            chain += f",afade=t=out:st={max(0, length - c.fade_out):.3f}:d={c.fade_out}"
        ms = int(c.start * 1000)
        chain += f",adelay={ms}|{ms}[c{i}]"
        fc.append(chain)
        groups[c.role].append(f"[c{i}]")
    labels = ["[a0]"]

    def mixed(name: str, ls: list[str]) -> str | None:
        if not ls:
            return None
        if len(ls) == 1:
            fc.append(f"{ls[0]}anull[{name}]")
        else:
            fc.append(f"{''.join(ls)}amix=inputs={len(ls)}:duration=longest:normalize=0[{name}]")
        return f"[{name}]"

    voice = mixed("voice", groups["voice"])
    music = mixed("music", groups["music"])
    sfx = mixed("sfx", groups["sfx"])
    if music:
        fc.append(f"{music}volume={tl.music_db}dB[musv]")
        music = "[musv]"
    if voice:
        if music and tl.duck_music_under_voice:
            fc.append(f"{voice}asplit=2[vo][vkey]")
            fc.append(f"{music}[vkey]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[musd]")
            labels += ["[vo]", "[musd]"]
        else:
            labels += [voice] + ([music] if music else [])
    elif music:
        labels.append(music)
    if sfx:
        labels.append(sfx)
    fc.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0,alimiter=limit=0.95,"
              f"atrim=0:{total:.3f}[aout]")
    mixed_out = work / "mixed.mp4"
    E.ffmpeg(*inputs, "-filter_complex", ";".join(fc), "-map", "0:v", "-map", "[aout]", "-c:v", "copy", *E.AENC,
             "-t", f"{total:.3f}", str(mixed_out))
    return E._check_output(mixed_out)


def render(tl: Timeline, resolve: Resolver, out: Path, progress: Progress = _noop, work_dir: Path | None = None) -> Path:
    total = tl.duration
    if total <= 0:
        raise ProcessingError("The timeline is empty", code="empty_timeline")
    with tempfile.TemporaryDirectory(dir=work_dir) as td:
        work = Path(td)
        progress(0.02, "Preparing clips")
        base = render_picture(tl, resolve, work, total, progress)
        progress(0.55, "Adding overlays")
        base = render_overlays(base, tl, resolve, work)
        progress(0.65, "Adding text")
        base = render_text(base, tl, work)
        progress(0.75, "Mixing audio")
        base = render_audio(base, tl, resolve, work, total)
        progress(0.88, "Normalising loudness")
        final = E.normalize_loudness(base, work / "loud.mp4", tl.target_lufs)
        progress(0.95, "Finishing file")
        E.faststart(final, out)
    progress(1.0, "Done")
    return E._check_output(out)
