"""Understands the request and the media, writes the creative plan (Claude, or rules when Claude is not
connected), estimates the cost, and turns a plan into a timeline."""
from __future__ import annotations

import math
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.agents.registry import select_agents
from app.modules.media.models import MediaAsset
from app.modules.media.service import materialize
from app.modules.model_router import router_engine
from app.modules.projects.models import Project
from app.modules.projects.schemas import ProductionSettings
from app.modules.providers.base import ProviderError, ProviderTask
from app.modules.skills.loader import select_skills
from app.modules.timeline.schemas import (AudioClip, OverlayClip, TextClip, Timeline, Track, Transition, VisualClip)
from app.modules.video_processing import engine as E
from app.modules.creative_orchestrator.schemas import CreativePlan, PlanScene

VISUAL_KINDS = ("video", "image")
BASE = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350), "21:9": (2560, 1080)}
SCALE = {"720p": 2 / 3, "1080p": 1.0, "4k": 2.0}


def dimensions(s: ProductionSettings) -> tuple[int, int]:
    w, h = BASE[s.aspect_ratio]
    k = SCALE[s.quality]
    return int(round(w * k / 2) * 2), int(round(h * k / 2) * 2)


def project_media(db: Session, project: Project) -> list[MediaAsset]:
    return list(db.scalars(select(MediaAsset).where(MediaAsset.org_id == project.org_id,
                                                    MediaAsset.project_id == project.id,
                                                    MediaAsset.status == "ready",
                                                    MediaAsset.source == "upload").order_by(MediaAsset.created_at)))


def flags_for(project: Project, s: ProductionSettings, media: list[MediaAsset], brand) -> set[str]:
    f = {"text"}
    if s.voiceover:
        f.add("voiceover")
    if s.subtitles:
        f.add("subtitles")
    if media:
        f.add("uploads")
    if brand is not None:
        f |= {"brand", "overlay"}
    if s.style:
        f.add("look")
    if s.target_languages:
        f.add("translation")
    return f


# ------------------------------------------------------------------ analysis
def analyze_media(media: list[MediaAsset], work: Path) -> dict:
    """Facts about every uploaded file, measured with ffprobe/ffmpeg (not guessed)."""
    work.mkdir(parents=True, exist_ok=True)
    out, sheets = [], []
    for a in media:
        item = {"asset_id": a.id, "kind": a.kind, "filename": a.filename, "duration": a.duration_seconds,
                "width": a.width, "height": a.height}
        path = materialize(a)
        if a.kind == "video":
            info = E.probe(path)
            item["has_audio"] = bool(info.get("audio"))
            item["scene_cuts"] = E.detect_scenes(path)[:40]
            if info.get("audio"):
                item["loudness"] = E.loudness(path)
                item["silences"] = E.detect_silence(path)[:20]
            sheet = work / f"sheet_{a.id}.jpg"
            E.contact_sheet(path, sheet, cols=3, rows=2)
            sheets.append(str(sheet))
        elif a.kind == "image":
            jpg = work / f"img_{a.id}.jpg"
            E.ffmpeg("-i", str(path), "-vf", "scale=640:-2", "-frames:v", "1", str(jpg))
            sheets.append(str(jpg))
        out.append(item)
    return {"assets": out, "frames": sheets}


# ------------------------------------------------------------------ planning
SYSTEM = ("You are the creative director of a video production studio. You plan; tools execute. "
          "Only use asset ids from the media list. Never invent medical, legal or product facts: if the request "
          "gives none, keep claims general and say so in notes. Keep on-screen text short. Write narration and "
          "on-screen text in the project language.")


def build_prompt(project: Project, s: ProductionSettings, analysis: dict, skills, brand, instructions: str) -> str:
    media_lines = [f"- {m['asset_id']}: {m['kind']} {m.get('filename')} duration={m.get('duration')}s "
                   f"{m.get('width')}x{m.get('height')} cuts={m.get('scene_cuts', [])[:10]}" for m in analysis["assets"]]
    brand_lines = []
    if brand is not None:
        brand_lines = [f"Brand '{brand.name}': colors {brand.colors}; fixed texts {brand.fixed_texts} (use exactly as "
                       f"written); rules: {brand.rules}. Do not change the logo, fixed texts or core colours."]
    return "\n".join([
        f"Project type: {project.project_type}. Language: {s.language}. Target duration: {s.duration_seconds}s. "
        f"Aspect {s.aspect_ratio}. Style: {s.style}. Platforms: {', '.join(s.platforms)}. "
        f"Voice-over: {s.voiceover}. Music: {s.music} ({s.music_mood}).",
        "", "Client request:", project.request_text or "(none)",
        *(["", "Extra instructions:", instructions] if instructions else []),
        "", "Uploaded media (the attached images are frames from these, in order):", *(media_lines or ["(none)"]),
        *([""] + brand_lines if brand_lines else []),
        "", "Studio skills to follow:", *[sk.prompt_block() for sk in skills],
        "", "Write the plan. Scene durations must add up to about the target duration.",
    ])


def _sentences(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"(?<=[.!؟?\n])\s+|[\n]+", text or "") if p.strip()]
    return parts


def rule_based_plan(project: Project, s: ProductionSettings, analysis: dict) -> CreativePlan:
    """Deterministic plan used when Claude is not connected: one scene per upload (or graphic cards),
    narration taken from the request, a title first and a call to action last."""
    visuals = [m for m in analysis["assets"] if m["kind"] in VISUAL_KINDS]
    n = max(len(visuals), math.ceil(s.duration_seconds / 6), 1)
    n = min(n, 40)
    each = round(s.duration_seconds / n, 2)
    sentences = _sentences(project.request_text)
    scenes = []
    for i in range(n):
        v = visuals[i] if i < len(visuals) else None
        src = "graphic"
        src_in = 0.0
        if v:
            src = "upload" if v["kind"] == "video" else "image"
            if v["kind"] == "video" and v.get("duration"):
                src_in = max(0.0, min(float(v["duration"]) - each, 0.0))
        text = sentences[i] if i < len(sentences) else ""
        style = "title" if i == 0 else ("cta" if i == n - 1 and n > 1 else ("kinetic" if src == "graphic" else "lower_third"))
        on_screen = (text[:60] if src == "graphic" or i == 0 else "").rstrip(" .۔")
        if src == "graphic" and not on_screen:
            on_screen = project.name
        scenes.append(PlanScene(purpose="opening" if i == 0 else ("closing" if i == n - 1 else "body"), duration=each,
                                visual_source=src, asset_id=v["asset_id"] if v else None, src_in=src_in,
                                narration=text if s.voiceover else "", on_screen_text=on_screen,
                                text_style=style if on_screen else "none",
                                camera="zoom_in" if i % 2 == 0 else "zoom_out", transition="fade"))
    return CreativePlan(title=project.name, objective=project.request_text[:200] or project.name, audience="general",
                        tone=s.style, hook=sentences[0] if sentences else project.name,
                        look="clean_medical" if project.project_type == "medical" else
                        ("cinematic" if s.style == "cinematic" else "none"),
                        music_mood=s.music_mood, cta=sentences[-1] if len(sentences) > 1 else "", scenes=scenes,
                        notes=["Written by the rule-based planner because Claude is not connected."])


def normalize_plan(plan: CreativePlan, s: ProductionSettings, analysis: dict) -> CreativePlan:
    known = {m["asset_id"]: m for m in analysis["assets"]}
    fixed: list[PlanScene] = []
    for sc in plan.scenes[:60]:
        sc = sc.model_copy()
        sc.duration = float(min(max(sc.duration or 3.0, 1.0), 120.0))
        if sc.visual_source in ("upload", "image"):
            m = known.get(sc.asset_id or "")
            want = "video" if sc.visual_source == "upload" else "image"
            if not m or m["kind"] != want:
                sc.visual_source, sc.asset_id = "graphic", None
            elif want == "video" and m.get("duration"):
                dur = float(m["duration"])
                sc.duration = min(sc.duration, max(1.0, dur))
                sc.src_in = float(min(max(sc.src_in or 0, 0), max(0.0, dur - sc.duration)))
        else:
            sc.asset_id = None
        if sc.text_style != "none" and not sc.on_screen_text.strip():
            sc.text_style = "none"
        sc.on_screen_text = sc.on_screen_text[:140]
        fixed.append(sc)
    if not fixed:
        raise AppError("The plan has no scenes", code="empty_plan")
    total = sum(x.duration for x in fixed)
    if total and abs(total - s.duration_seconds) / s.duration_seconds > 0.15:
        k = s.duration_seconds / total
        for x in fixed:
            if x.visual_source != "upload":
                x.duration = round(max(1.0, x.duration * k), 2)
    return plan.model_copy(update={"scenes": fixed})


def make_plan(db: Session, project: Project, s: ProductionSettings, analysis: dict, *, brand=None,
              instructions: str = "", job_id: str | None = None, on_cost=None) -> tuple[CreativePlan, str, list]:
    agents = select_agents(project.project_type, flags_for(project, s, analysis["assets"], brand))
    skills = select_skills(project.project_type, [a["id"] for a in agents])
    prompt = build_prompt(project, s, analysis, skills, brand, instructions)
    task = ProviderTask(capability="llm.plan", prompt=prompt, system=SYSTEM, schema=CreativePlan, language=s.language,
                        inputs={"images": analysis.get("frames", [])[:12]})
    try:
        res = router_engine.execute(db, task, org_id=project.org_id, tier=s.tier, job_id=job_id,
                                    project_id=project.id, on_cost=on_cost)
        plan = res.data if isinstance(res.data, CreativePlan) else CreativePlan.model_validate(res.data)
        source = f"{res.provider}:{res.model}"
    except (AppError, ProviderError) as e:
        if getattr(e, "code", "") not in ("no_provider",) and not isinstance(e, ProviderError):
            raise
        plan, source = rule_based_plan(project, s, analysis), "rules"
    return normalize_plan(plan, s, analysis), source, [sk.id for sk in skills]


# ------------------------------------------------------------------ cost
def estimate(plan: CreativePlan, s: ProductionSettings) -> dict:
    """Credits the cheapest suitable connected provider would charge for each step (0 for local engines)."""
    w, h = dimensions(s)
    lines: list[dict] = []

    def cheapest(task: ProviderTask, label: str) -> None:
        c = router_engine.candidates(task, s.tier)
        lines.append({"step": label, "capability": task.capability,
                      "provider": c[0].provider.id if c else None,
                      "credits": c[0].estimate if c else 0, "available": bool(c)})

    for i, sc in enumerate(plan.scenes):
        if sc.visual_source in ("generate", "graphic"):
            cheapest(ProviderTask(capability="video.text_to_video", duration=sc.duration, width=w, height=h,
                                  aspect=s.aspect_ratio, language=s.language), f"scene {i + 1} visual")
    narration = " ".join(sc.narration for sc in plan.scenes if sc.narration)
    if s.voiceover and narration:
        cheapest(ProviderTask(capability="speech.tts", text=narration, language=s.language), "voice-over")
    if s.music:
        cheapest(ProviderTask(capability="music.generate", duration=sum(x.duration for x in plan.scenes)), "music")
    total = sum(x["credits"] for x in lines)
    from app.modules.billing.service import PRODUCTION_TIERS
    mult = PRODUCTION_TIERS[s.tier]["cost_multiplier"]
    return {"credits": int(math.ceil(total * mult)) + 5, "base_credits": total, "tier": s.tier,
            "platform_fee_credits": 5, "lines": lines,
            "unavailable": [x["step"] for x in lines if not x["available"]]}


# ------------------------------------------------------------------ timeline
def plan_to_timeline(plan: CreativePlan, s: ProductionSettings, *, scene_assets: dict, baked_text: set,
                     voice: list[dict], brand=None) -> Timeline:
    w, h = dimensions(s)
    colors = (brand.colors if brand is not None else None) or {}
    primary = colors.get("primary", "#0F172A")
    secondary = colors.get("secondary", "#1E3A8A")
    text_color = colors.get("text", "#FFFFFF")
    accent = colors.get("accent", "#F59E0B")
    vclips, tclips, aclips = [], [], []
    t = 0.0
    for i, sc in enumerate(plan.scenes):
        tr = None
        if i > 0 and sc.transition != "cut":
            tr = Transition(type=sc.transition, duration=0.5)
        start = max(0.0, t - (tr.duration if tr else 0))
        dur = sc.duration
        aid = scene_assets.get(str(i))
        effects = [{"type": "look", "params": {"name": plan.look}}] if plan.look != "none" else []
        if sc.visual_source == "upload" and sc.asset_id:
            vc = VisualClip(id=f"v{i}", type="video", asset_id=sc.asset_id, start=start, duration=dur, src_in=sc.src_in,
                            transition_in=tr, effects=effects, motion="none", label=sc.purpose)
        elif sc.visual_source == "image" and sc.asset_id:
            vc = VisualClip(id=f"v{i}", type="image", asset_id=sc.asset_id, start=start, duration=dur,
                            motion=sc.camera, transition_in=tr, effects=effects, label=sc.purpose)
        elif aid:
            vc = VisualClip(id=f"v{i}", type="video", asset_id=aid, start=start, duration=dur, transition_in=tr,
                            motion="none", label=sc.purpose)
        else:
            vc = VisualClip(id=f"v{i}", type="color", color=primary, gradient_to=secondary, start=start, duration=dur,
                            transition_in=tr, label=sc.purpose)
        vclips.append(vc)
        if sc.text_style != "none" and str(i) not in baked_text:
            style = {"kinetic": "title", "title": "title", "lower_third": "lower_third", "cta": "cta"}[sc.text_style]
            tclips.append(TextClip(id=f"t{i}", text=sc.on_screen_text, start=start + 0.3,
                                   duration=max(0.5, dur - 0.6), style=style, color=text_color,
                                   box_color=accent if style in ("cta", "lower_third") else None,
                                   animation="slide_up" if style == "lower_third" else "pop"))
        t = start + dur
    if s.medical_disclaimer:
        last = vclips[-1]
        tclips.append(TextClip(id="disclaimer", text=s.medical_disclaimer, start=round(last.start, 3),
                               duration=round(max(1.0, last.duration), 3), style="caption", position="top",
                               color=text_color))
    for v in voice:
        sc_start = next((c.start for c in vclips if c.id == f"v{v['scene']}"), 0.0)
        aclips.append(AudioClip(id=f"vo{v['scene']}", asset_id=v["asset_id"], role="voice", start=sc_start + 0.2,
                                duration=v["duration"]))
    tracks = [Track(id="video", kind="video", clips=vclips)]
    if brand is not None and brand.logo_asset_id:
        tracks.append(Track(id="brand", kind="overlay", clips=[
            OverlayClip(id="logo", asset_id=brand.logo_asset_id, start=0, duration=round(t, 3),
                        position="top_right" if s.language not in ("ar", "fa", "ur", "he") else "top_left",
                        scale=0.12, opacity=0.95)]))
    if tclips:
        tracks.append(Track(id="text", kind="text", clips=tclips))
    if aclips:
        tracks.append(Track(id="voice", kind="audio", clips=aclips))
    return Timeline(width=w, height=h, fps=s.fps, background="#000000", tracks=tracks,
                    font=(brand.fonts or {}).get("body") if brand is not None else None)
