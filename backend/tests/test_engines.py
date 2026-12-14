"""Router, skills, agents, QA, branding and the motion-graphics adapters."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from app.modules.providers.base import ProviderTask


def test_skills_and_agents_are_consistent():
    from app.modules.agents.registry import AGENTS, validate_registry
    from app.modules.skills.loader import load_all, validate
    assert len(load_all()) == 40 and validate() == []
    assert len(AGENTS) == 25 and validate_registry() == []


def test_router_picks_configured_providers_and_respects_budget(env, monkeypatch):
    from app.core.errors import AppError
    from app.modules.providers import motion_renderers
    monkeypatch.setattr(motion_renderers, "find_chrome", lambda: None)   # same result with or without Chrome on the machine
    from app.modules.model_router.router_engine import candidates
    t = ProviderTask(capability="video.text_to_video", prompt="x", duration=5, width=1280, height=720, fps=30)
    c = candidates(t, "economy")
    assert c and c[0].provider.id == "local_motion"
    assert {x.provider.id for x in c} == {"local_motion"}   # Remotion/HyperFrames need Chrome, Runway/Veo keys
    assert all(x.estimate == 0 for x in candidates(t, "economy", budget_left=0))   # only free engines fit
    llm = ProviderTask(capability="llm.plan", prompt="x")
    assert candidates(llm, "balanced") == []             # Claude only when ANTHROPIC_API_KEY is set


def test_providers_endpoint_lists_status(user):
    rows = user.get("/providers").json()["providers"]
    by = {r["id"]: r for r in rows}
    assert by["anthropic"]["configured"] is False and by["local_motion"]["configured"] is True
    assert "hyperframes" in by and "remotion" in by


def test_qa_fixes_loudness(tmp_path):
    from app.modules.quality_control.engine import QASpec, run_qa
    from app.modules.video_processing import engine as E
    src = tmp_path / "quiet.mp4"
    E.ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4", "-f", "lavfi", "-i",
             "sine=frequency=440:sample_rate=48000:d=4", "-af", "volume=-30dB", "-shortest",
             *E.ENC, *E.AENC, str(src))
    path, rep = run_qa(src, QASpec(width=640, height=360, fps=30, duration=4), tmp_path)
    first = {c["id"]: c["status"] for c in rep["first_pass"]}
    assert first["loudness"] == "fail" and rep["passed"] and rep["fixes"]
    assert abs(E.loudness(path)["integrated_lufs"] + 14) < 1.5


def test_brand_lock_needs_approval(user):
    kit = user.post("/brand-kits", json={"name": "Clinic", "colors": {"primary": "#0EA5E9"},
                                         "fixed_texts": {"tagline": "ابتسامتك أولاً"}}).json()
    assert set(kit["locked"]) >= {"colors", "fixed_texts", "logo_asset_id"}
    r = user.patch(f"/brand-kits/{kit['id']}", json={"name": "Clinic 2", "colors": {"primary": "#FF0000"}}).json()
    assert r["applied"] == ["name"] and r["brand_kit"]["colors"]["primary"] == "#0EA5E9"
    cr = r["pending_approval"]
    k = user.post(f"/brand-kits/{kit['id']}/changes/{cr['id']}/decide", json={"approve": True}).json()
    assert k["colors"]["primary"] == "#FF0000" and k["version"] == 3


class FakeRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, env, cwd, timeout):
        import subprocess
        self.calls.append((cmd, env, cwd))
        if "lint" in cmd:
            body = json.dumps({"ok": True, "errorCount": 0, "warningCount": 0, "findings": []})
            return subprocess.CompletedProcess(cmd, 0, body, "")
        out = Path(cmd[cmd.index("-o") + 1]) if "-o" in cmd else Path(cmd[6])
        shutil.copy(Path(__file__).parent / "_media" / "clip.mp4", out)
        return subprocess.CompletedProcess(cmd, 0, "", "")


def test_motion_renderer_adapters(env, tmp_path, monkeypatch):
    from app.modules.providers import motion_renderers as M
    monkeypatch.setenv("CCS_CHROME_PATH", "/usr/bin/true")
    monkeypatch.setenv("CCS_REMOTION_LICENSE", "individual")
    from app.core.config import get_settings
    get_settings.cache_clear()
    task = ProviderTask(capability="video.text_to_video", prompt="", duration=4, width=1280, height=720, fps=30,
                        language="ar", out_dir=str(tmp_path),
                        inputs={"lines": [{"text": "عيادة الابتسامة", "style": "title"}],
                                "colors": {"background": "#0F172A", "accent": "#F59E0B"}})
    monkeypatch.setattr(M._NodeRenderer, "node_ok", lambda self: True)   # the runner is faked, so npm install is not needed
    for cls in (M.HyperFramesProvider, M.RemotionProvider):
        prov = cls()
        fake = FakeRunner()
        prov.runner = fake
        assert prov.is_configured(), prov.status()
        res = prov.run(task)
        assert Path(res.files[0]).exists()
        cmd, env_, _ = fake.calls[-1]
        assert cmd[:3] == ["npx", "--no-install", "hyperframes" if cls is M.HyperFramesProvider else "remotion"]
        if cls is M.HyperFramesProvider:
            assert env_["HYPERFRAMES_NO_TELEMETRY"] == "1"
        else:
            props = json.loads(Path(next(a.split("=", 1)[1] for a in cmd if a.startswith("--props="))).read_text())
            assert props["direction"] == "rtl" and props["lines"][0]["text"] == "عيادة الابتسامة"
    monkeypatch.delenv("CCS_REMOTION_LICENSE")
    get_settings.cache_clear()
    assert not M.RemotionProvider().is_configured()     # no licence choice, no Remotion


@pytest.mark.skipif(not (Path(__file__).resolve().parents[2] / "renderers/hyperframes/node_modules/.bin/hyperframes").exists(),
                    reason="HyperFrames not installed")
def test_hyperframes_composition_passes_official_lint(tmp_path):
    from app.modules.motion_graphics.compositions import MotionLine, MotionSpec, hyperframes_project
    from app.modules.providers.motion_renderers import HyperFramesProvider
    spec = MotionSpec(width=1080, height=1920, fps=30, duration=5, language="ar",
                      lines=[MotionLine("ابتسامتك تبدأ من هنا", 0, 2.5, "title"),
                             MotionLine("احجز الآن", 2.5, 5, "cta")])
    d = hyperframes_project(spec, tmp_path / "hf")
    report = HyperFramesProvider().lint(d)
    assert report["errorCount"] == 0
