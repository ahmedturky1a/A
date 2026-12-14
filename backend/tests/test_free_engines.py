"""Free engines: Piper speech, Ollama language model, and the Claude refusal-fallback switch."""
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel

from app.core.config import get_settings
from app.modules.model_router import router_engine
from app.modules.providers import registry
from app.modules.providers.base import ProviderTask, ProviderUnavailable
from app.modules.providers.claude import ClaudeProvider
from app.modules.providers.free_local import OllamaProvider, PiperSpeechProvider


@pytest.fixture
def setting(monkeypatch):
    def set_(**kw):
        for k, v in kw.items():
            monkeypatch.setattr(get_settings(), k, v)
    return set_


def _fake_piper(cmd, input, capture_output, timeout):
    out = Path(cmd[cmd.index("-f") + 1])
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
        w.writeframes(b"\0\0" * 22050)
    _fake_piper.calls.append((cmd, input.decode()))
    return SimpleNamespace(returncode=0, stderr=b"")


def test_piper_speaks_arabic_and_router_prefers_it(tmp_path, setting, monkeypatch):
    voices = tmp_path / "voices"
    voices.mkdir()
    setting(piper_voices_dir=str(voices), piper_bin=sys.executable)
    p = PiperSpeechProvider(runner=_fake_piper)
    assert not p.is_configured()                       # no voice yet
    (voices / "ar_JO-kareem-medium.onnx").write_bytes(b"x")
    (voices / "ar_JO-kareem-medium.onnx.json").write_text("{}")
    assert p.is_configured() and p.languages() == ("ar",)

    _fake_piper.calls = []
    res = p.run(ProviderTask(capability="speech.tts", text="مرحباً  بكم\nفي الاستوديو", language="ar", out_dir=tmp_path))
    assert res.files[0].stat().st_size > 1000 and res.credits == 0
    cmd, text = _fake_piper.calls[0]
    assert cmd[cmd.index("-m") + 1].endswith("ar_JO-kareem-medium.onnx") and text == "مرحباً بكم في الاستوديو"
    with pytest.raises(ProviderUnavailable):
        p.run(ProviderTask(capability="speech.tts", text="hi", language="fr", out_dir=tmp_path))

    monkeypatch.setitem(registry.providers(), "piper", p)
    c = router_engine.candidates(ProviderTask(capability="speech.tts", text="نص", language="ar"), "economy")
    assert c and c[0].provider.id == "piper" and c[0].estimate == 0


class Shot(BaseModel):
    title: str
    seconds: float


class FakeHttp:
    def __init__(self, status=200, body=None, exc=None):
        self.status, self.body, self.exc, self.sent = status, body, exc, None

    def post(self, url, json, timeout):
        self.sent = (url, json)
        if self.exc:
            raise self.exc
        return httpx.Response(self.status, json=self.body, request=httpx.Request("POST", url))


def test_ollama_structured_answer(setting):
    setting(ollama_url="http://ollama:11434/")
    http = FakeHttp(body={"model": "qwen2.5:7b", "message": {"role": "assistant",
                                                           "content": '{"title": "افتتاح", "seconds": 4}'},
                          "done": True, "done_reason": "stop", "prompt_eval_count": 50, "eval_count": 9})
    res = OllamaProvider(client=http).run(ProviderTask(capability="llm.plan", prompt="خطة", system="sys",
                                                       schema=Shot))
    assert res.data == Shot(title="افتتاح", seconds=4) and res.credits == 0
    url, body = http.sent
    assert url == "http://ollama:11434/api/chat" and body["stream"] is False
    assert body["format"]["properties"]["title"]["type"] == "string"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


def test_ollama_errors_let_the_router_move_on(setting):
    setting(ollama_url=None)
    assert not OllamaProvider().is_configured()
    setting(ollama_url="http://ollama:11434")
    with pytest.raises(ProviderUnavailable, match="ollama pull"):
        OllamaProvider(client=FakeHttp(status=404, body={"error": "model not found"})).run(
            ProviderTask(capability="llm.write", prompt="x"))
    with pytest.raises(ProviderUnavailable):
        OllamaProvider(client=FakeHttp(exc=httpx.ConnectError("refused"))).run(
            ProviderTask(capability="llm.write", prompt="x"))


class FakeAnthropic:
    def __init__(self):
        self.kwargs = None
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create, parse=self.parse))

    def parse(self, output_format=None, **kw):
        return self.create(**kw)

    def create(self, **kw):
        self.kwargs = kw
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="ok")],
                               usage=SimpleNamespace(input_tokens=10, output_tokens=2), model=kw["model"])


@pytest.mark.parametrize("on", [True, False])
def test_claude_refusal_fallbacks_switch(setting, on):
    setting(claude_refusal_fallbacks=on)
    p = ClaudeProvider()
    p._client = FakeAnthropic()
    assert p.run(ProviderTask(capability="llm.write", prompt="hi")).data == "ok"
    assert ("fallbacks" in p._client.kwargs) is on
    assert ("betas" in p._client.kwargs) is on


VOICES = Path(get_settings().piper_voices_dir)


@pytest.mark.skipif(not (VOICES / "ar_JO-kareem-medium.onnx").exists(), reason="Arabic Piper voice not downloaded")
def test_piper_real_arabic_voice(tmp_path):
    from app.modules.video_processing.engine import probe
    p = PiperSpeechProvider()
    assert p.is_configured()
    res = p.run(ProviderTask(capability="speech.tts", text="أهلاً بكم في استوديو الإبداع.", language="ar",
                             out_dir=tmp_path))
    assert probe(res.files[0])["duration"] > 1.0


def test_claude_decline_is_a_clear_error_not_a_retry(user, setting, monkeypatch):
    """A refusal stops planning with a 'declined' error the app can show; no other model is tried."""
    class Refusing(FakeAnthropic):
        def create(self, **kw):
            self.kwargs = kw
            return SimpleNamespace(stop_reason="refusal", stop_details=SimpleNamespace(category="cyber"),
                                   content=[], usage=SimpleNamespace(input_tokens=5, output_tokens=0), model=kw["model"])

    p = ClaudeProvider()
    p._client = Refusing()
    monkeypatch.setattr(p, "is_configured", lambda: True)
    monkeypatch.setitem(registry.providers(), "anthropic", p)
    proj = user.post("/projects", json={"name": "x", "project_type": "advertisement", "mode": "professional",
                                        "request_text": "إعلان قصير", "settings": {"duration_seconds": 6}}).json()
    r = user.post(f"/projects/{proj['id']}/plan", json={})
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "declined" and err["details"]["category"] == "cyber"
    assert "fallbacks" not in p._client.kwargs
