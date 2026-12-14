from __future__ import annotations

from functools import lru_cache

from app.modules.providers.base import ProviderAdapter
from app.modules.providers.claude import ClaudeProvider
from app.modules.providers.elevenlabs import ElevenLabsProvider, NotConnectedVideoProvider
from app.modules.providers.free_local import OllamaProvider, PiperSpeechProvider
from app.modules.providers.local import LocalMotionProvider, LocalMusicProvider, LocalSpeechProvider
from app.modules.providers.motion_renderers import HyperFramesProvider, RemotionProvider


@lru_cache
def providers() -> dict[str, ProviderAdapter]:
    items: list[ProviderAdapter] = [
        ClaudeProvider(), ElevenLabsProvider(), LocalMotionProvider(), LocalSpeechProvider(), LocalMusicProvider(),
        PiperSpeechProvider(), OllamaProvider(),
        RemotionProvider(), HyperFramesProvider(),
        NotConnectedVideoProvider("runway", "Runway (not connected)", "https://docs.dev.runwayml.com/", 0.85),
        NotConnectedVideoProvider("google_veo", "Google Veo (not connected)",
                                  "https://cloud.google.com/vertex-ai/generative-ai/docs/video/overview", 0.9),
    ]
    return {p.id: p for p in items}


def register(p: ProviderAdapter) -> None:
    providers()[p.id] = p
