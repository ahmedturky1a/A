"""Turns a motion-graphics request (timed text lines, colours, logo) into the input each renderer needs:
props JSON for the Remotion MotionScene composition, or a self-contained HyperFrames HTML project."""
from __future__ import annotations

import html
import json
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.core.config import get_settings

ARABIC = re.compile(r"[؀-ۿ]")
STYLES = ("title", "subtitle", "lower_third", "cta", "kinetic")


@dataclass
class MotionLine:
    text: str
    start: float
    end: float
    style: str = "title"


@dataclass
class MotionSpec:
    width: int
    height: int
    fps: int
    duration: float
    lines: list[MotionLine] = field(default_factory=list)
    background: str = "#0F172A"
    background_to: str = "#1E3A8A"
    text_color: str = "#FFFFFF"
    accent_color: str = "#F59E0B"
    font_family: str | None = None
    logo: Path | None = None
    language: str = "ar"

    @property
    def direction(self) -> str:
        if self.language in ("ar", "fa", "ur", "he"):
            return "rtl"
        return "rtl" if any(ARABIC.search(l.text) for l in self.lines) else "ltr"

    def validate(self) -> None:
        if self.width % 2 or self.height % 2 or self.duration <= 0:
            raise ValueError("width/height must be even and duration positive")
        for l in self.lines:
            if l.style not in STYLES or not (0 <= l.start < l.end <= self.duration + 0.01) or not l.text.strip():
                raise ValueError(f"invalid line: {l}")
        for c in (self.background, self.background_to, self.text_color, self.accent_color):
            if not re.fullmatch(r"#[0-9A-Fa-f]{6}", c):
                raise ValueError(f"invalid colour {c}")


def remotion_props(spec: MotionSpec, public_dir: Path) -> dict:
    """Props for renderers/remotion MotionScene. The logo is copied into public/ (staticFile)."""
    spec.validate()
    logo = None
    if spec.logo:
        public_dir.mkdir(parents=True, exist_ok=True)
        logo = f"logo_{abs(hash(str(spec.logo))) % 10**8}{spec.logo.suffix}"
        shutil.copyfile(spec.logo, public_dir / logo)
    return {"width": spec.width, "height": spec.height, "fps": spec.fps, "duration": spec.duration,
            "background": spec.background, "backgroundTo": spec.background_to, "textColor": spec.text_color,
            "accentColor": spec.accent_color, "fontFamily": spec.font_family or get_settings().font_family,
            "direction": spec.direction, "logo": logo, "lines": [asdict(l) for l in spec.lines]}


_CSS = """
*{box-sizing:border-box}html,body{margin:0;background:#000}
#root{position:relative;overflow:hidden;font-family:'%(font)s',sans-serif;direction:%(dir)s;
 background:linear-gradient(135deg,%(bg)s,%(bg2)s)}
.clip{position:absolute;left:8%%;right:8%%;color:%(fg)s;font-weight:700;line-height:1.25;text-align:center;
 text-shadow:0 4px 18px rgba(0,0,0,.45);opacity:0}
.title{top:38%%;font-size:%(title)dpx}.kinetic{top:38%%;font-size:%(title)dpx}
.subtitle{bottom:9%%;font-size:%(sub)dpx}
.cta{top:62%%;font-size:%(cta)dpx}.cta span{background:%(accent)s;padding:.25em .9em;border-radius:999px}
.lower_third{bottom:8%%;font-size:%(sub)dpx;text-align:%(side)s}
.lower_third span{background:%(accent)s;padding:.3em .8em;border-radius:8px;display:inline-block}
.kinetic .w{display:inline-block;margin:0 .15em}
#logo{position:absolute;top:4%%;%(logo_side)s:4%%;width:12%%;opacity:0}
"""


def hyperframes_project(spec: MotionSpec, project_dir: Path) -> Path:
    """Writes a HyperFrames project (index.html + local GSAP + logo) and returns its folder.
    Follows the documented contract: root data-composition-id/data-start/data-duration/data-width/data-height,
    timed clips with id/data-start/data-duration, and one paused GSAP timeline registered in window.__timelines."""
    spec.validate()
    project_dir.mkdir(parents=True, exist_ok=True)
    gsap = get_settings().renderers_root / "hyperframes" / "node_modules" / "gsap" / "dist" / "gsap.min.js"
    if gsap.exists():
        shutil.copyfile(gsap, project_dir / "gsap.min.js")
    rtl = spec.direction == "rtl"
    css = _CSS % {"font": spec.font_family or get_settings().font_family, "dir": spec.direction,
                  "bg": spec.background, "bg2": spec.background_to, "fg": spec.text_color, "accent": spec.accent_color,
                  "title": int(spec.height * 0.085), "sub": int(spec.height * 0.05), "cta": int(spec.height * 0.07),
                  "side": "right" if rtl else "left", "logo_side": "left" if rtl else "right"}
    clips, tweens = [], []
    for i, l in enumerate(spec.lines):
        cid = f"line{i}"
        dur = round(l.end - l.start, 3)
        if l.style == "kinetic":
            words = "".join(f'<span class="w">{html.escape(w)}</span>' for w in l.text.split())
            inner = words
            tweens.append(f'tl.fromTo("#{cid}",{{opacity:0}},{{opacity:1,duration:0.01}},{l.start});')
            tweens.append(f'tl.fromTo("#{cid} .w",{{y:40,opacity:0}},{{y:0,opacity:1,duration:0.35,stagger:0.12,'
                          f'ease:"back.out(1.7)"}},{l.start});')
        else:
            inner = f"<span>{html.escape(l.text)}</span>"
            frm = "{x:%d,opacity:0}" % (120 if rtl else -120) if l.style == "lower_third" else "{scale:0.85,opacity:0}"
            to = "{x:0,opacity:1,duration:0.45,ease:\"power3.out\"}" if l.style == "lower_third" else \
                 "{scale:1,opacity:1,duration:0.45,ease:\"back.out(1.6)\"}"
            tweens.append(f'tl.fromTo("#{cid}",{frm},{to},{l.start});')
        tweens.append(f'tl.to("#{cid}",{{opacity:0,duration:0.25}},{max(l.start, l.end - 0.25)});')
        clips.append(f'<div id="{cid}" class="clip {l.style}" data-start="{l.start}" data-duration="{dur}" '
                     f'data-track-index="{i + 1}">{inner}</div>')
    if spec.logo:
        name = "logo" + spec.logo.suffix
        shutil.copyfile(spec.logo, project_dir / name)
        clips.append(f'<img id="logo" class="clip-logo" src="{name}" data-start="0" data-duration="{spec.duration}" '
                     f'data-track-index="{len(spec.lines) + 1}" alt="">')
        tweens.append('tl.to("#logo",{opacity:1,duration:0.4},0.1);')
    doc = f"""<!doctype html>
<html lang="{html.escape(spec.language)}" dir="{spec.direction}">
<head>
<meta charset="UTF-8">
<script src="gsap.min.js"></script>
<style>{css}#root{{width:{spec.width}px;height:{spec.height}px}}</style>
</head>
<body>
<div id="root" data-composition-id="ccs" data-start="0" data-duration="{spec.duration}" data-fps="{spec.fps}"
     data-width="{spec.width}" data-height="{spec.height}">
{chr(10).join(clips)}
</div>
<script>
window.__timelines = window.__timelines || {{}};
const tl = gsap.timeline({{ paused: true }});
{chr(10).join(tweens)}
tl.set({{}}, {{}}, {spec.duration});
window.__timelines.ccs = tl;
</script>
</body>
</html>
"""
    (project_dir / "index.html").write_text(doc, encoding="utf-8")
    (project_dir / "spec.json").write_text(json.dumps(asdict(spec), default=str, ensure_ascii=False), encoding="utf-8")
    return project_dir
