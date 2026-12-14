"""Motion-graphics renderers that run locally from code: Remotion (React) and HyperFrames (HTML + GSAP).

Both render real MP4 files by driving headless Chrome, so both are 'configured' only when Node, their npm
packages and a Chrome binary are present. When they are not, the model router falls back to local_motion.

Licences (checked against the official texts):
- Remotion: free for individuals, non-profits and for-profit companies of up to 3 employees; larger companies
  need a Company License. Off until CCS_REMOTION_LICENSE says which licence applies.
- HyperFrames: Apache-2.0, no per-render fees. GSAP (its animation library) is under GSAP's free Standard License.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Callable

from app.core.config import get_settings
from app.modules.motion_graphics.compositions import MotionLine, MotionSpec, hyperframes_project, remotion_props
from app.modules.providers.base import (ModelSpec, ProviderAdapter, ProviderRejected, ProviderResult, ProviderTask,
                                        ProviderUnavailable)

REMOTION_LICENSES = ("individual", "small_company", "nonprofit", "evaluation", "company")
Runner = Callable[[list[str], dict, Path, float], subprocess.CompletedProcess]


def _run(cmd: list[str], env: dict, cwd: Path, timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def find_chrome() -> str | None:
    s = get_settings()
    if s.chrome_path and Path(s.chrome_path).exists():
        return s.chrome_path
    for name in ("chrome-headless-shell", "chromium", "chromium-browser", "google-chrome"):
        p = shutil.which(name)
        if p:
            return p
    for root in (Path.home() / ".cache" / "hyperframes", Path.home() / ".cache" / "puppeteer",
                 get_settings().renderers_root / "remotion" / "node_modules" / ".remotion"):
        if root.exists():
            for p in root.rglob("chrome-headless-shell"):
                if p.is_file() and os.access(p, os.X_OK):
                    return str(p)
    return None


def spec_from_task(task: ProviderTask) -> MotionSpec:
    inp = task.inputs
    raw = [l if isinstance(l, dict) else vars(l) for l in inp.get("lines", [])]
    # lines without times share the clip evenly
    span = max(0.6, task.duration - 0.4) / max(1, len(raw))
    lines = [MotionLine(text=l["text"], start=float(l.get("start", 0.2 + k * span)),
                        end=float(l.get("end", 0.2 + (k + 1) * span)), style=l.get("style", "title"))
             for k, l in enumerate(raw)]
    if not lines and (task.text or task.prompt):
        lines = [MotionLine(text=(task.text or task.prompt)[:120], start=0.2, end=max(0.6, task.duration - 0.2),
                            style="kinetic" if task.style == "kinetic" else "title")]
    colors = inp.get("colors") or {}
    logo = inp.get("logo")
    return MotionSpec(width=task.width, height=task.height, fps=task.fps, duration=task.duration, lines=lines,
                      background=colors.get("background", "#0F172A"), background_to=colors.get("background_to", "#1E3A8A"),
                      text_color=colors.get("text", "#FFFFFF"), accent_color=colors.get("accent", "#F59E0B"),
                      font_family=inp.get("font"), logo=Path(logo) if logo else None, language=task.language)


class _NodeRenderer(ProviderAdapter):
    folder = ""
    runner: Runner = staticmethod(_run)

    @property
    def root(self) -> Path:
        return get_settings().renderers_root / self.folder

    def node_ok(self) -> bool:
        return shutil.which(get_settings().node_bin) is not None and (self.root / "node_modules").exists()

    def env(self, chrome: str | None) -> dict:
        e = dict(os.environ)
        if chrome:
            e["PUPPETEER_EXECUTABLE_PATH"] = chrome
            e["CHROME_PATH"] = chrome
        return e

    def missing(self) -> list[str]:
        out = []
        if not self.node_ok():
            out.append(f"node + npm install in renderers/{self.folder}")
        if not find_chrome():
            out.append("headless Chrome (set CCS_CHROME_PATH)")
        return out

    def is_configured(self) -> bool:
        return not self.missing()

    def status(self) -> dict:
        d = super().status()
        d["missing"] = self.missing()
        return d

    def _exec(self, cmd: list[str], env: dict, cwd: Path, out: Path) -> None:
        timeout = float(get_settings().ffmpeg_timeout_seconds)
        try:
            r = self.runner(cmd, env, cwd, timeout)
        except subprocess.TimeoutExpired as exc:
            raise ProviderUnavailable(f"{self.id} timed out", provider=self.id) from exc
        if r.returncode != 0 or not out.exists() or out.stat().st_size == 0:
            tail = (r.stderr or r.stdout or "")[-800:]
            raise ProviderUnavailable(f"{self.id} render failed: {tail}", provider=self.id)


class RemotionProvider(_NodeRenderer):
    id = "remotion"
    name = "Remotion (React motion graphics)"
    folder = "remotion"
    docs_url = "https://www.remotion.dev/docs/cli/render"
    models = [ModelSpec(id="remotion-motion-scene", capabilities=("video.text_to_video",), quality=0.7, speed=0.5,
                        credits_per_unit=0, max_duration=300, aspects=("16:9", "9:16", "1:1", "4:5", "21:9"),
                        notes="Animated titles, kinetic typography, lower thirds, CTA and logo; RTL aware")]

    def missing(self) -> list[str]:
        out = super().missing()
        lic = get_settings().remotion_license
        if lic not in REMOTION_LICENSES:
            out.append("CCS_REMOTION_LICENSE (Remotion needs a Company License above 3 employees)")
        return out

    def command(self, props_file: Path, out: Path, chrome: str | None, spec: MotionSpec) -> list[str]:
        cmd = ["npx", "--no-install", "remotion", "render", "src/index.ts", "MotionScene", str(out),
               f"--props={props_file}", "--codec=h264", "--log=warn", "--concurrency=2"]
        if chrome:
            cmd.append(f"--browser-executable={chrome}")
        return cmd

    def run(self, task: ProviderTask, progress=None) -> ProviderResult:
        t0 = time.monotonic()
        spec = spec_from_task(task)
        if not spec.lines:
            raise ProviderRejected("motion graphics needs at least one text line", provider=self.id)
        out_dir = Path(task.out_dir or ".")
        out_dir.mkdir(parents=True, exist_ok=True)
        rid = uuid.uuid4().hex[:10]
        props = remotion_props(spec, self.root / "public")
        props_file = out_dir / f"remotion_{rid}.json"
        props_file.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
        out = out_dir / f"remotion_{rid}.mp4"
        chrome = find_chrome()
        if progress:
            progress(0.1, "Rendering with Remotion")
        self._exec(self.command(props_file, out, chrome, spec), self.env(chrome), self.root, out)
        return ProviderResult(provider=self.id, model="remotion-motion-scene", files=[out],
                              seconds=time.monotonic() - t0, data={"props": props})


class HyperFramesProvider(_NodeRenderer):
    id = "hyperframes"
    name = "HyperFrames (HTML + GSAP motion graphics)"
    folder = "hyperframes"
    docs_url = "https://hyperframes.heygen.com/guides/rendering"
    models = [ModelSpec(id="hyperframes-html", capabilities=("video.text_to_video",), quality=0.72, speed=0.55,
                        credits_per_unit=0, max_duration=300, aspects=("16:9", "9:16", "1:1", "4:5", "21:9"),
                        notes="HTML compositions animated with GSAP; Claude can also write the HTML directly")]

    def missing(self) -> list[str]:
        out = super().missing()
        if not get_settings().hyperframes_enabled:
            out.append("CCS_HYPERFRAMES_ENABLED")
        return out

    def env(self, chrome: str | None) -> dict:
        e = super().env(chrome)
        e.update({"HYPERFRAMES_NO_TELEMETRY": "1", "DO_NOT_TRACK": "1", "HYPERFRAMES_NO_UPDATE_CHECK": "1",
                  "HYPERFRAMES_NO_AUTO_INSTALL": "1"})
        return e

    def lint(self, project: Path) -> dict:
        r = self.runner(["npx", "--no-install", "hyperframes", "lint", str(project), "--json"], self.env(None),
                        self.root, 120)
        try:
            return json.loads(r.stdout[r.stdout.index("{"):])
        except ValueError:
            return {"ok": r.returncode == 0, "raw": (r.stdout or r.stderr)[-800:]}

    def command(self, project: Path, out: Path, spec: MotionSpec, quality: str = "looks") -> list[str]:
        return ["npx", "--no-install", "hyperframes", "render", str(project), "-o", str(out), "-f", str(spec.fps),
                "-q", quality, "--format", "mp4", "--quiet"]

    def run(self, task: ProviderTask, progress=None) -> ProviderResult:
        t0 = time.monotonic()
        out_dir = Path(task.out_dir or ".")
        rid = uuid.uuid4().hex[:10]
        project = out_dir / f"hyperframes_{rid}"
        spec = spec_from_task(task)
        if task.inputs.get("html"):          # Claude-written composition
            project.mkdir(parents=True, exist_ok=True)
            (project / "index.html").write_text(task.inputs["html"], encoding="utf-8")
            gsap = self.root / "node_modules" / "gsap" / "dist" / "gsap.min.js"
            if gsap.exists():
                shutil.copyfile(gsap, project / "gsap.min.js")
        else:
            if not spec.lines:
                raise ProviderRejected("motion graphics needs at least one text line", provider=self.id)
            hyperframes_project(spec, project)
        report = self.lint(project)
        errors = report.get("errorCount", report.get("errors", 0))
        if isinstance(errors, list):
            errors = len(errors)
        if errors:
            raise ProviderRejected(f"HyperFrames lint found {errors} error(s)", provider=self.id, details=report)
        out = out_dir / f"hyperframes_{rid}.mp4"
        chrome = find_chrome()
        if progress:
            progress(0.15, "Rendering with HyperFrames")
        self._exec(self.command(project, out, spec, task.inputs.get("quality", "looks")), self.env(chrome),
                   self.root, out)
        return ProviderResult(provider=self.id, model="hyperframes-html", files=[out], seconds=time.monotonic() - t0,
                              data={"project": str(project), "lint": report})
