"""ElevenLabs text-to-speech (real HTTP integration).

Checked against the official reference on 2026-12-14:
POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128
header xi-api-key; JSON body {"text", "model_id"}; the response body is the audio file.
eleven_multilingual_v2 is the documented default and supports Arabic (10,000 characters per request)."""
from __future__ import annotations

import time
from pathlib import Path

import httpx

from app.core.config import get_settings
from app.modules.providers.base import (ModelSpec, ProviderAdapter, ProviderRejected, ProviderResult, ProviderTask,
                                        ProviderTransient, ProviderUnavailable)

API = "https://api.elevenlabs.io"
LANGS = ("ar", "en", "fr", "de", "es", "it", "pt", "tr", "hi", "ja", "ko", "zh", "ru", "nl", "pl", "id", "fa", "ur")


class ElevenLabsProvider(ProviderAdapter):
    id = "elevenlabs"
    name = "ElevenLabs speech"
    docs_url = "https://elevenlabs.io/docs/api-reference/text-to-speech/convert"

    def __init__(self) -> None:
        self.models = [ModelSpec(id=get_settings().elevenlabs_model, capabilities=("speech.tts",), quality=0.9,
                                 speed=0.6, credits_per_unit=20, unit="1k_chars", languages=LANGS,
                                 notes="Natural multilingual voice, Arabic included")]

    def is_configured(self) -> bool:
        s = get_settings()
        return bool(s.elevenlabs_api_key and s.elevenlabs_default_voice_id)

    def run(self, task: ProviderTask, progress=None) -> ProviderResult:
        s = get_settings()
        if not self.is_configured():
            raise ProviderUnavailable("ElevenLabs key or voice is not set", provider=self.id)
        if len(task.text) > 10000:
            raise ProviderRejected("Text is longer than one request allows (10,000 characters)", provider=self.id)
        voice = task.inputs.get("voice_id") or s.elevenlabs_default_voice_id
        t0 = time.monotonic()
        try:
            r = httpx.post(f"{API}/v1/text-to-speech/{voice}", params={"output_format": "mp3_44100_128"},
                           headers={"xi-api-key": s.elevenlabs_api_key, "Content-Type": "application/json"},
                           json={"text": task.text, "model_id": task.model or s.elevenlabs_model},
                           timeout=s.provider_timeout_seconds)
        except httpx.HTTPError as e:
            raise ProviderTransient(f"Could not reach ElevenLabs: {e}", provider=self.id) from e
        if r.status_code == 429 or r.status_code >= 500:
            raise ProviderTransient(f"ElevenLabs returned {r.status_code}", provider=self.id)
        if r.status_code in (401, 403):
            raise ProviderUnavailable("ElevenLabs rejected the key or the plan", provider=self.id)
        if r.status_code != 200 or not r.content:
            raise ProviderRejected(f"ElevenLabs returned {r.status_code}", provider=self.id, details=r.text[:300])
        out = Path(task.out_dir or ".") / f"el_{int(t0 * 1000)}.mp3"
        out.write_bytes(r.content)
        credits = self.estimate(self.models[0], task)
        return ProviderResult(provider=self.id, model=task.model or s.elevenlabs_model, files=[out], credits=credits,
                              seconds=time.monotonic() - t0, usage={"characters": len(task.text)})


class NotConnectedVideoProvider(ProviderAdapter):
    """Listed so the router and the admin page show what a premium tier would use. Not implemented:
    integrate from the provider's official docs before enabling; the router never selects it."""
    implemented = False

    def __init__(self, pid: str, name: str, docs: str, quality: float):
        self.id, self.name, self.docs_url = pid, name, docs
        self.models = [ModelSpec(id=f"{pid}-default", capabilities=("video.text_to_video", "video.image_to_video"),
                                 quality=quality, speed=0.3, credits_per_unit=50, max_duration=10)]

    def is_configured(self) -> bool:
        return False
