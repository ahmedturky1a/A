"""The 25 specialist agents. An agent is a role with a contract: what it reads, what it returns, which engine
operations / provider capabilities it may use, its limits and quality bar. The orchestrator activates only the
agents a project needs (see select_agents) and logs every run (AgentRun)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from app.modules.providers.base import CAPABILITIES
from app.modules.video_processing.engine import OPS


@dataclass(frozen=True)
class AgentSpec:
    id: str
    name: str
    responsibility: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    ops: tuple[str, ...] = ()            # engine operations it may call
    capabilities: tuple[str, ...] = ()   # provider capabilities it may use (through the model router)
    limits: str = ""
    quality: str = ""
    on_error: str = "Report the failing step to the Production Recovery Agent with the error and inputs."
    stage: str = "creative_planning"
    always: bool = False
    project_types: tuple[str, ...] = ()  # empty = decided by conditions
    when: tuple[str, ...] = ()           # conditions on the plan: voiceover, subtitles, music, uploads, brand, medical...

    def to_dict(self) -> dict:
        return asdict(self)


A = AgentSpec
AGENTS: list[AgentSpec] = [
    A("creative_director", "Creative Director", "Sets the concept, tone, hook and visual direction that every other agent follows.",
      ("brief", "audience", "platforms", "brand_kit"), ("concept", "tone", "hook", "visual_style"),
      capabilities=("llm.plan",), limits="Never changes brand logo/colours or the client's facts.",
      quality="Concept answers the brief's objective in one sentence; hook lands in the first 3 seconds.", always=True),
    A("production_planner", "Production Planner", "Turns the concept into stages, scenes, durations, assets and a cost estimate.",
      ("concept", "settings", "uploads"), ("plan", "scene_list", "cost_estimate"), capabilities=("llm.plan",),
      limits="Plan must fit the budget and the requested duration ±10%.", quality="Every scene has a source (upload, generation or graphic).",
      always=True),
    A("scriptwriter", "Scriptwriter", "Writes narration and on-screen text in the requested language.",
      ("concept", "scene_list", "language"), ("script", "narration", "on_screen_text"), capabilities=("llm.write",),
      limits="Medical/legal claims only as provided by the client.", quality="Narration fits scene durations at ~2.3 words/second (Arabic ~2).",
      when=("voiceover", "text")),
    A("storyboard", "Storyboard Artist", "Describes each shot: framing, motion, text and transitions.",
      ("scene_list", "script"), ("storyboard",), ops=("extract_frame", "contact_sheet"), capabilities=("llm.plan",),
      quality="One frame description per scene with camera move and duration.", always=True),
    A("video_director", "Video Director", "Decides the shot order and pacing of the final cut.",
      ("storyboard", "media_analysis"), ("edit_decision_list",), capabilities=("llm.plan",), stage="editing", always=True),
    A("cinematography", "Cinematography", "Chooses framing, aspect, camera motion and looks per shot.",
      ("storyboard", "aspect_ratio"), ("shot_specs",), ops=("reframe", "image_to_video", "apply_look"),
      project_types=("new_video", "advertisement", "text_to_video", "images_to_video", "custom")),
    A("video_editor", "Video Editor", "Builds the timeline: cuts, trims, ordering, transitions, speed.",
      ("edit_decision_list", "media"), ("timeline",), ops=("trim", "concat", "crossfade", "speed", "remove_silences", "detect_scenes"),
      stage="editing", always=True, quality="No black gaps or jump cuts unless intended; total length within ±10%."),
    A("motion_graphics", "Motion Graphics", "Animated titles, lower thirds, kinetic typography, CTAs, rendered with HyperFrames or Remotion when available.",
      ("script", "brand_kit"), ("text_layers",), ops=("burn_text", "color_card"), capabilities=("video.text_to_video",),
      project_types=("motion_graphics", "advertisement", "medical", "educational", "text_to_video"), when=("text",)),
    A("animation_2d", "2D Animation", "Procedural 2D movement of images and shapes (Ken Burns, slides, pops).",
      ("storyboard", "images"), ("animated_clips",), ops=("image_to_video",), capabilities=("video.image_to_video",),
      project_types=("images_to_video", "motion_graphics", "educational")),
    A("animation_3d", "3D Animation", "3D scenes and camera moves through Blender when a Blender worker is present.",
      ("storyboard",), ("3d_clips",), limits="Only runs when a Blender worker is configured; otherwise the plan uses 2D.",
      project_types=("custom",), when=("3d",)),
    A("vfx", "VFX", "Green screen, privacy blur, logo removal on the client's own footage, overlays.",
      ("media", "shot_specs"), ("vfx_clips",), ops=("chroma_key", "blur_region", "delogo", "overlay_image"),
      limits="Never removes third-party watermarks from footage the client does not own.", when=("vfx",)),
    A("compositing", "Compositing", "Layers overlays, picture-in-picture and brand elements on the timeline.",
      ("timeline", "brand_kit"), ("timeline",), ops=("overlay_image",), stage="editing", when=("brand", "overlay")),
    A("colorist", "Colorist", "Correction and grading: exposure, white balance, looks, LUTs, consistency between shots.",
      ("timeline", "style"), ("color_settings",), ops=("color_adjust", "apply_look", "apply_lut"),
      stage="video_processing", when=("uploads", "look")),
    A("audio_engineer", "Audio Engineer", "Cleans, mixes, ducks and masters audio to the platform loudness.",
      ("timeline", "voice", "music"), ("mix",), ops=("denoise_audio", "mix_audio", "normalize_loudness", "loudness"),
      stage="audio_processing", always=True, quality="-14 LUFS ±1 for social, true peak ≤ -1 dBTP, no clipping."),
    A("voiceover", "Voiceover", "Produces narration with the best available voice for the language.",
      ("narration", "language"), ("voice_track",), capabilities=("speech.tts",), stage="asset_generation",
      limits="Voice cloning only with documented consent of the voice owner.", when=("voiceover",)),
    A("subtitle", "Subtitles", "Timed captions, styling and burn-in or soft subtitle tracks.",
      ("narration", "timeline"), ("srt", "caption_layers"), ops=("write_srt", "burn_subtitles", "mux_soft_subtitles"),
      capabilities=("speech.stt",), stage="subtitles", when=("subtitles",)),
    A("localization", "Localization", "Translates script and captions; adapts text direction and fonts.",
      ("script", "target_languages"), ("translations",), capabilities=("llm.write",), stage="subtitles",
      when=("translation",), quality="Meaning preserved; RTL text rendered with shaping; numbers/units kept."),
    A("brand_identity", "Brand Identity", "Applies the client's logo, colours, fonts, intro/outro and rules.",
      ("brand_kit",), ("brand_layers",), ops=("overlay_image", "burn_text"), stage="editing", when=("brand",),
      limits="Never alters the logo, primary colours or fixed texts without approval."),
    A("medical_reviewer", "Medical Content Reviewer", "Flags medical claims that are unsupported, absolute or need a disclaimer.",
      ("script",), ("medical_review",), capabilities=("llm.review",), project_types=("medical",), stage="qa",
      limits="Flags only; never rewrites medical facts without the client's approval."),
    A("advertising_specialist", "Advertising Specialist", "Hook, offer, CTA and platform best practice for ads.",
      ("concept", "platforms"), ("ad_notes",), capabilities=("llm.plan",), project_types=("advertisement",)),
    A("model_router", "AI Model Router", "Chooses provider/model per generation task within the budget, with fallback.",
      ("task", "tier", "budget"), ("route",), stage="asset_generation", always=True),
    A("visual_qi", "Visual Quality Inspector", "Black/frozen frames, safe margins, text readability, consistency.",
      ("render",), ("visual_report",), ops=("detect_black", "detect_freeze", "contact_sheet"), capabilities=("llm.review",),
      stage="qa", always=True),
    A("audio_qi", "Audio Quality Inspector", "Loudness, clipping, silence, presence of audio.",
      ("render",), ("audio_report",), ops=("loudness", "volume_stats", "detect_silence"), stage="qa", always=True),
    A("technical_qi", "Technical Quality Inspector", "Integrity, codec, resolution, fps, duration, bitrate, A/V sync.",
      ("render", "settings"), ("technical_report",), ops=("probe",), stage="qa", always=True),
    A("recovery", "Production Recovery", "Decides retry, fallback provider, or safe auto-fix when a stage or check fails.",
      ("job_state", "errors", "qa_report"), ("recovery_actions",), ops=("normalize_loudness", "faststart", "export"),
      stage="qa", always=True, limits="No paid re-generation beyond the remaining budget."),
]
BY_ID = {a.id: a for a in AGENTS}


def validate_registry() -> list[str]:
    problems = []
    for a in AGENTS:
        problems += [f"{a.id}: unknown op {o}" for o in a.ops if o not in OPS]
        problems += [f"{a.id}: unknown capability {c}" for c in a.capabilities if c not in CAPABILITIES]
    return problems


def select_agents(project_type: str, flags: set[str]) -> list[dict]:
    """Only the agents this project needs, each with the reason it was picked."""
    out = []
    for a in AGENTS:
        reason = None
        if a.always:
            reason = "core production role"
        elif project_type in a.project_types:
            reason = f"project type {project_type}"
        else:
            hit = [w for w in a.when if w in flags]
            if hit:
                reason = "needed for " + ", ".join(hit)
        if reason:
            out.append({"id": a.id, "name": a.name, "stage": a.stage, "reason": reason})
    return out
