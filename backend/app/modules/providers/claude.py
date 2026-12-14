"""Claude (Anthropic API) via the official SDK: planning, writing, translation and review.

Credentials: ANTHROPIC_API_KEY, or a profile from `ant auth login`. Model and effort come from settings
(claude-opus-5-5, effort medium). When Claude declines (stop_reason "refusal") the step stops with a clear
"declined" error; nothing is retried on another model. CCS_CLAUDE_REFUSAL_FALLBACKS=true turns on the server-side
refusal fallbacks instead."""
from __future__ import annotations

import base64
import time
from pathlib import Path
from typing import Any, Callable

from app.core.config import get_settings
from app.modules.providers.base import (ModelSpec, ProviderAdapter, ProviderDeclined, ProviderRejected, ProviderResult, ProviderTask,
                                        ProviderTransient, ProviderUnavailable)

# USD per million tokens for cost accounting (claude-opus-5-5: $4 in / $20 out).
PRICES = {"claude-opus-5-5": (4.0, 20.0)}


class ClaudeProvider(ProviderAdapter):
    id = "anthropic"
    name = "Claude (Anthropic)"
    docs_url = "https://platform.claude.com/docs"

    def __init__(self) -> None:
        model = get_settings().claude_model
        self.models = [ModelSpec(id=model, capabilities=("llm.plan", "llm.write", "llm.review"), quality=0.95,
                                 speed=0.6, credits_per_unit=5, unit="request",
                                 notes="Plans and reviews; never renders pixels itself")]
        self._client = None

    def is_configured(self) -> bool:
        if get_settings().anthropic_api_key:
            return True
        # `ant auth login` stores a profile the SDK reads without an env var
        cfg = Path.home() / ".config" / "anthropic"
        return cfg.exists() and any(cfg.rglob("*"))

    def client(self):
        if self._client is None:
            import anthropic
            key = get_settings().anthropic_api_key
            self._client = anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
        return self._client

    def run(self, task: ProviderTask, progress: Callable[[float, str], None] | None = None) -> ProviderResult:
        import anthropic

        s = get_settings()
        model = task.model or s.claude_model
        content: list[dict[str, Any]] = []
        for img in task.inputs.get("images", [])[:12]:
            data = base64.standard_b64encode(Path(img).read_bytes()).decode()
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
        content.append({"type": "text", "text": task.prompt})
        kwargs: dict[str, Any] = dict(
            model=model, max_tokens=16000, messages=[{"role": "user", "content": content}],
            output_config={"effort": task.effort or s.claude_effort},
        )
        if s.claude_refusal_fallbacks:
            kwargs.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        if task.system:
            kwargs["system"] = task.system
        t0 = time.monotonic()
        try:
            if task.schema is not None:
                resp = self.client().beta.messages.parse(output_format=task.schema, **kwargs)
            else:
                resp = self.client().beta.messages.create(**kwargs)
        except anthropic.AuthenticationError as e:
            raise ProviderUnavailable("Claude credentials are missing or invalid", provider=self.id) from e
        except anthropic.PermissionDeniedError as e:
            raise ProviderUnavailable("This API key cannot use the model", provider=self.id) from e
        except anthropic.NotFoundError as e:
            raise ProviderUnavailable(f"Model {model} not found for this account", provider=self.id) from e
        except anthropic.RateLimitError as e:
            raise ProviderTransient("Claude rate limit reached", provider=self.id) from e
        except anthropic.BadRequestError as e:
            raise ProviderRejected(f"Claude rejected the request: {e.message}", provider=self.id) from e
        except anthropic.APIStatusError as e:
            if e.status_code >= 500:
                raise ProviderTransient(f"Claude server error {e.status_code}", provider=self.id) from e
            raise ProviderRejected(f"Claude error {e.status_code}", provider=self.id) from e
        except anthropic.APIConnectionError as e:
            raise ProviderTransient("Could not reach the Claude API", provider=self.id) from e
        if resp.stop_reason == "refusal":
            cat = getattr(getattr(resp, "stop_details", None), "category", None)
            raise ProviderDeclined("Claude declined this request", provider=self.id, details={"category": cat})
        if resp.stop_reason == "max_tokens":
            raise ProviderTransient("Claude's answer was cut off", provider=self.id)
        if task.schema is not None:
            data = resp.parsed_output
            if data is None:
                raise ProviderTransient("Claude's answer did not match the plan format", provider=self.id)
        else:
            data = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        u = resp.usage
        pin, pout = PRICES.get(model, (4.0, 20.0))
        usd = (u.input_tokens * pin + u.output_tokens * pout) / 1_000_000
        from app.modules.billing.service import usd_to_credits
        return ProviderResult(provider=self.id, model=getattr(resp, "model", model), data=data,
                              credits=max(1, usd_to_credits(usd)), seconds=time.monotonic() - t0,
                              usage={"input_tokens": u.input_tokens, "output_tokens": u.output_tokens})
