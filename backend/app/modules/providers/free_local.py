"""Free, self-hosted AI engines: no account, no key, no per-use cost.

Piper (speech) - https://github.com/OHF-Voice/piper1-gpl, GPL-3.0. Called as a separate program, never imported,
  so it stays a separate work from this code. Voices from https://huggingface.co/rhasspy/piper-voices (MIT).
  Arabic voice: ar_JO-kareem-medium. Put <voice>.onnx and <voice>.onnx.json in CCS_PIPER_VOICES_DIR.
Ollama (language model) - https://docs.ollama.com/api/chat, MIT. POST {url}/api/chat with
  {"model", "messages", "stream": false, "format": <JSON schema>}; the answer is message.content.
  Default model qwen2.5:7b (Apache-2.0, writes Arabic). Set CCS_OLLAMA_URL to turn it on."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from app.core.config import get_settings
from app.modules.providers.base import (ModelSpec, ProviderAdapter, ProviderRejected, ProviderResult, ProviderTask,
                                        ProviderTransient, ProviderUnavailable)

# language -> Piper voice name, first match wins
PIPER_VOICES = {"ar": ("ar_JO-kareem-medium", "ar_JO-kareem-low"), "en": ("en_US-lessac-medium", "en_US-amy-medium")}


class PiperSpeechProvider(ProviderAdapter):
    id = "piper"
    name = "Piper speech (free, offline)"
    docs_url = "https://github.com/OHF-Voice/piper1-gpl"

    def __init__(self, runner=subprocess.run) -> None:
        self.runner = runner
        self.models = [ModelSpec(id="piper", capabilities=("speech.tts",), quality=0.55, speed=0.85,
                                 credits_per_unit=0, unit="1k_chars", languages=self.languages() or ("ar", "en"),
                                 notes="Free offline voice, Arabic and English")]

    def voices_dir(self) -> Path:
        return Path(get_settings().piper_voices_dir)

    def binary(self) -> str | None:
        b = get_settings().piper_bin
        return b if Path(b).is_file() else shutil.which(b)

    def voice_for(self, lang: str) -> Path | None:
        for name in PIPER_VOICES.get(lang, ()):
            p = self.voices_dir() / f"{name}.onnx"
            if p.is_file() and p.with_suffix(".onnx.json").is_file():
                return p
        return None

    def languages(self) -> tuple[str, ...]:
        return tuple(lang for lang in PIPER_VOICES if self.voice_for(lang))

    def is_configured(self) -> bool:
        return bool(self.binary() and self.languages())

    def supports(self, m: ModelSpec, task: ProviderTask) -> bool:
        return task.capability == "speech.tts" and self.voice_for(task.language) is not None

    def run(self, task: ProviderTask, progress=None) -> ProviderResult:
        voice, binary = self.voice_for(task.language), self.binary()
        if not voice or not binary:
            raise ProviderUnavailable(f"No Piper voice for '{task.language}'", provider=self.id)
        t0 = time.monotonic()
        out = Path(task.out_dir or ".") / f"piper_{int(t0 * 1000)}.wav"
        # one line = one sentence; Piper reads stdin
        text = " ".join(task.text.split())
        try:
            r = self.runner([binary, "-m", str(voice), "-f", str(out)], input=text.encode(), capture_output=True,
                            timeout=get_settings().provider_timeout_seconds)
        except subprocess.TimeoutExpired as e:
            raise ProviderTransient("Piper took too long", provider=self.id) from e
        if r.returncode != 0 or not out.is_file() or out.stat().st_size < 1000:
            raise ProviderRejected("Piper could not read this text", provider=self.id,
                                   details=(r.stderr or b"")[-300:].decode(errors="replace"))
        return ProviderResult(provider=self.id, model=voice.stem, files=[out], seconds=time.monotonic() - t0,
                              usage={"characters": len(text)})


class OllamaProvider(ProviderAdapter):
    id = "ollama"
    name = "Ollama language model (free, self-hosted)"
    docs_url = "https://docs.ollama.com/api/chat"

    def __init__(self, client=None) -> None:
        self._client = client
        s = get_settings()
        self.models = [ModelSpec(id=s.ollama_model, capabilities=("llm.plan", "llm.write"), quality=0.6, speed=0.3,
                                 credits_per_unit=0, unit="request",
                                 notes="Plans and scripts on your own server; slower than Claude")]

    def is_configured(self) -> bool:
        return bool(get_settings().ollama_url)

    def client(self):
        return self._client or httpx

    def run(self, task: ProviderTask, progress=None) -> ProviderResult:
        s = get_settings()
        if not s.ollama_url:
            raise ProviderUnavailable("CCS_OLLAMA_URL is not set", provider=self.id)
        messages = ([{"role": "system", "content": task.system}] if task.system else []) + [
            {"role": "user", "content": task.prompt}]
        body = {"model": task.model or s.ollama_model, "messages": messages, "stream": False,
                "options": {"temperature": 0.2 if task.schema is not None else 0.7}}
        if task.schema is not None:
            body["format"] = task.schema.model_json_schema()
        t0 = time.monotonic()
        try:
            r = self.client().post(f"{s.ollama_url.rstrip('/')}/api/chat", json=body, timeout=s.ollama_timeout_seconds)
        except httpx.TimeoutException as e:
            raise ProviderTransient("The local model took too long", provider=self.id) from e
        except httpx.HTTPError as e:
            raise ProviderUnavailable(f"Could not reach Ollama at {s.ollama_url}", provider=self.id) from e
        if r.status_code == 404:
            raise ProviderUnavailable(f"Model {body['model']} is not pulled on the Ollama server "
                                      f"(run: ollama pull {body['model']})", provider=self.id)
        if r.status_code >= 500:
            raise ProviderTransient(f"Ollama returned {r.status_code}", provider=self.id)
        if r.status_code != 200:
            raise ProviderRejected(f"Ollama returned {r.status_code}", provider=self.id, details=r.text[:300])
        out = r.json()
        content = (out.get("message") or {}).get("content", "")
        if out.get("done_reason") == "length":
            raise ProviderTransient("The local model's answer was cut off", provider=self.id)
        data = content
        if task.schema is not None:
            try:
                data = task.schema.model_validate_json(content)
            except ValueError:
                try:
                    data = task.schema.model_validate(json.loads(content))
                except ValueError as e:
                    raise ProviderTransient("The local model's answer did not match the plan format",
                                            provider=self.id) from e
        return ProviderResult(provider=self.id, model=out.get("model", body["model"]), data=data,
                              seconds=time.monotonic() - t0,
                              usage={"input_tokens": out.get("prompt_eval_count", 0),
                                     "output_tokens": out.get("eval_count", 0)})
