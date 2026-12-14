"""The creative plan Claude writes (and the rule-based planner falls back to). Kept free of numeric
constraints so it can be used as a structured-output schema; limits are enforced by normalize_plan()."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

TextStyle = Literal["none", "title", "lower_third", "cta", "kinetic"]
Camera = Literal["zoom_in", "zoom_out", "pan_left", "pan_right", "none"]
TransitionKind = Literal["cut", "fade", "dissolve", "slideleft", "slideright", "wipeleft", "fadeblack"]
Look = Literal["none", "cinematic", "warm", "cool", "vivid", "mono", "clean_medical", "vintage"]


class PlanScene(BaseModel):
    purpose: str = Field(description="What this scene does for the viewer")
    duration: float = Field(description="Seconds")
    visual_source: Literal["upload", "image", "generate", "graphic"] = Field(
        description="upload = a video the client uploaded, image = an uploaded picture, "
                    "graphic = animated text/brand card, generate = an AI video model")
    asset_id: str | None = Field(default=None, description="Id of the uploaded video or image, from the media list")
    src_in: float = Field(default=0, description="Where to start inside the uploaded video, seconds")
    visual_prompt: str = Field(default="", description="For generate: what the shot shows")
    narration: str = Field(default="", description="Voice-over spoken during this scene, in the project language")
    on_screen_text: str = Field(default="", description="Short text shown on screen, in the project language")
    text_style: TextStyle = "none"
    camera: Camera = "zoom_in"
    transition: TransitionKind = "fade"


class CreativePlan(BaseModel):
    title: str
    objective: str
    audience: str
    tone: str
    hook: str
    look: Look = "none"
    music_mood: str = "calm"
    cta: str = ""
    scenes: list[PlanScene]
    notes: list[str] = Field(default_factory=list, description="Risks, assumptions and things the client should check")


class ReviewOut(BaseModel):
    score: float = Field(description="0 to 10")
    verdict: str
    issues: list[str] = Field(default_factory=list)


# ------------------------------------------------------------------ API
class PlanRequest(BaseModel):
    instructions: str = Field(default="", max_length=5000)


class PlanOut(BaseModel):
    version_no: int
    source: str
    plan: CreativePlan
    estimate: dict
    agents: list[dict]
    skills: list[str]


class ProduceIn(BaseModel):
    use_approved_plan: bool = True


class ReviseIn(BaseModel):
    base_job_id: str | None = None
    from_stage: Literal["creative_planning", "asset_generation", "editing", "audio_processing", "subtitles",
                        "rendering", "export"] = "audio_processing"
    settings_patch: dict = Field(default_factory=dict)
    instructions: str = Field(default="", max_length=5000)
