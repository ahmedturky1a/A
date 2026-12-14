"""Local engines that need no external account: they make real files with ffmpeg on this server.
They are the economy path and the fallback when no paid provider is configured or the budget is spent."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from app.modules.providers.base import ModelSpec, ProviderAdapter, ProviderRejected, ProviderResult, ProviderTask
from app.modules.video_processing import engine as E

PALETTES = {
    "": ("#0B132B", "#1C2541"), "medical": ("#0B3C5D", "#328CC1"), "luxury": ("#111111", "#3D2C1E"),
    "energetic": ("#FF4E50", "#F9D423"), "calm": ("#1D4350", "#A43931"), "corporate": ("#141E30", "#243B55"),
    "nature": ("#134E5E", "#71B280"),
}


class LocalMotionProvider(ProviderAdapter):
    id = "local_motion"
    name = "Local motion graphics (ffmpeg)"
    models = [
        ModelSpec(id="gradient-card", capabilities=("video.text_to_video",), quality=0.3, speed=0.95,
                  credits_per_unit=0, max_duration=120, notes="Animated gradient background for titles/explainers"),
        ModelSpec(id="ken-burns", capabilities=("video.image_to_video",), quality=0.45, speed=0.9,
                  credits_per_unit=0, max_duration=120, notes="Pan/zoom over a still image"),
    ]

    def run(self, task: ProviderTask, progress: Callable[[float, str], None] | None = None) -> ProviderResult:
        t0 = time.monotonic()
        out_dir = Path(task.out_dir or ".")
        out = out_dir / f"{self.id}_{int(t0 * 1000)}.mp4"
        if task.capability == "video.image_to_video":
            img = task.inputs.get("image")
            if not img:
                raise ProviderRejected("image_to_video needs an image", provider=self.id)
            E.image_to_video(img, out, task.duration, task.width, task.height, task.fps,
                             task.inputs.get("motion", "zoom_in"))
            model = "ken-burns"
        else:
            c0, c1 = PALETTES.get(task.style, PALETTES[""])
            E.color_card(out, task.duration, task.width, task.height, c0, task.fps, gradient_to=c1)
            model = "gradient-card"
        return ProviderResult(provider=self.id, model=model, files=[out], seconds=time.monotonic() - t0)


class LocalSpeechProvider(ProviderAdapter):
    id = "local_tts"
    name = "Offline speech (flite, English only)"
    models = [ModelSpec(id="flite-slt", capabilities=("speech.tts",), quality=0.15, speed=0.95, credits_per_unit=0,
                        unit="1k_chars", languages=("en",), notes="Robotic draft voice; Arabic needs ElevenLabs")]

    def run(self, task: ProviderTask, progress=None) -> ProviderResult:
        t0 = time.monotonic()
        out = Path(task.out_dir or ".") / f"tts_{int(t0 * 1000)}.wav"
        E.tts_flite(task.text, out)
        return ProviderResult(provider=self.id, model="flite-slt", files=[out], seconds=time.monotonic() - t0)


class LocalMusicProvider(ProviderAdapter):
    id = "local_music"
    name = "Procedural music bed"
    models = [ModelSpec(id="pads-v1", capabilities=("music.generate",), quality=0.25, speed=0.9, credits_per_unit=0,
                        max_duration=900, notes="Royalty-free chord pad bed for drafts")]

    def run(self, task: ProviderTask, progress=None) -> ProviderResult:
        t0 = time.monotonic()
        out = Path(task.out_dir or ".") / f"music_{int(t0 * 1000)}.wav"
        E.procedural_music(out, task.duration, task.inputs.get("mood") or task.style or "calm",
                           int(task.inputs.get("bpm", 90)), int(task.inputs.get("seed", 7)))
        return ProviderResult(provider=self.id, model="pads-v1", files=[out], seconds=time.monotonic() - t0)
