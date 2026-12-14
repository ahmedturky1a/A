"""Provider adapter contract. Claude plans; these adapters execute (generate video, speech, music...).

Each adapter declares its models with capabilities, limits, cost and quality so the model router can choose,
and implements one call: run(task) -> ProviderResult. Async providers implement submit/status/result and
inherit run() which polls with a timeout."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

CAPABILITIES = (
    "llm.plan",            # understand a request and write a production plan
    "llm.write",           # scripts, captions, titles, translations
    "llm.review",          # creative/QA review from frames + transcript
    "video.text_to_video",
    "video.image_to_video",
    "image.generate",
    "speech.tts",
    "speech.stt",
    "music.generate",
)


class ProviderError(Exception):
    retryable = False

    def __init__(self, message: str, *, provider: str = "", details: Any = None):
        super().__init__(message)
        self.provider = provider
        self.details = details


class ProviderUnavailable(ProviderError):
    """Not configured, down, or out of quota: the router tries the next candidate."""
    retryable = True


class ProviderTransient(ProviderError):
    """Rate limit / 5xx / network: retry the same provider with backoff, then fall back."""
    retryable = True


class ProviderRejected(ProviderError):
    """The request itself was refused (content policy, bad input). Falling back would not help."""


class ProviderDeclined(ProviderRejected):
    """The model declined to answer (e.g. Claude's stop_reason "refusal"). Shown to the user as is."""


@dataclass
class ModelSpec:
    id: str
    capabilities: tuple[str, ...]
    quality: float            # 0..1, editorial judgement, used only for ranking
    speed: float              # 0..1
    credits_per_unit: float   # credits per unit (second of output, 1k characters, request...)
    unit: str = "second"
    max_duration: float | None = None
    resolutions: tuple[str, ...] = ()
    aspects: tuple[str, ...] = ("16:9", "9:16", "1:1", "4:5")
    languages: tuple[str, ...] = ("*",)
    notes: str = ""


@dataclass
class ProviderTask:
    capability: str
    model: str | None = None
    prompt: str = ""
    text: str = ""
    language: str = "ar"
    duration: float = 5.0
    width: int = 1920
    height: int = 1080
    aspect: str = "16:9"
    fps: int = 30
    style: str = ""
    inputs: dict[str, Any] = field(default_factory=dict)   # e.g. {"image": Path, "voice_id": "..."}
    out_dir: Path | None = None
    schema: Any = None                                       # pydantic model for structured LLM output
    system: str | None = None
    effort: str | None = None


@dataclass
class ProviderResult:
    provider: str
    model: str
    files: list[Path] = field(default_factory=list)
    data: Any = None
    credits: int = 0
    usage: dict = field(default_factory=dict)
    seconds: float = 0.0


class ProviderAdapter:
    id: str = ""
    name: str = ""
    implemented: bool = True
    docs_url: str = ""
    models: list[ModelSpec] = []

    def is_configured(self) -> bool:
        return True

    def status(self) -> dict:
        return {"id": self.id, "name": self.name, "implemented": self.implemented,
                "configured": self.implemented and self.is_configured(), "docs_url": self.docs_url,
                "models": [m.__dict__ for m in self.models]}

    def model(self, model_id: str | None, capability: str) -> ModelSpec:
        for m in self.models:
            if (model_id is None or m.id == model_id) and capability in m.capabilities:
                return m
        raise ProviderRejected(f"{self.id} has no model for {capability}", provider=self.id)

    def supports(self, m: ModelSpec, task: ProviderTask) -> bool:
        if task.capability not in m.capabilities:
            return False
        if m.max_duration and task.duration > m.max_duration and task.capability.startswith(("video", "music")):
            return False
        if task.aspect not in m.aspects and task.capability.startswith("video"):
            return False
        if "*" not in m.languages and task.language not in m.languages and task.capability.startswith("speech"):
            return False
        return True

    def estimate(self, m: ModelSpec, task: ProviderTask) -> int:
        units = {"second": task.duration, "1k_chars": max(1, len(task.text or task.prompt)) / 1000,
                 "request": 1}.get(m.unit, 1)
        return int(round(m.credits_per_unit * units))

    # synchronous providers override run(); asynchronous ones override submit/poll/fetch
    def run(self, task: ProviderTask, progress: Callable[[float, str], None] | None = None) -> ProviderResult:
        job_ref = self.submit(task)
        deadline = time.monotonic() + task.inputs.get("timeout", 600)
        while True:
            st = self.poll(job_ref)
            if progress:
                progress(st.get("progress", 0.0), st.get("message", "Generating"))
            if st["state"] == "succeeded":
                return self.fetch(job_ref, task)
            if st["state"] == "failed":
                raise ProviderRejected(st.get("message", "generation failed"), provider=self.id)
            if time.monotonic() > deadline:
                raise ProviderTransient("generation timed out", provider=self.id)
            time.sleep(st.get("retry_after", 5))

    def submit(self, task: ProviderTask) -> str:
        raise NotImplementedError

    def poll(self, ref: str) -> dict:
        raise NotImplementedError

    def fetch(self, ref: str, task: ProviderTask) -> ProviderResult:
        raise NotImplementedError
