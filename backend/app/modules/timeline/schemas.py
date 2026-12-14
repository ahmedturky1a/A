"""Timeline stored as structured data (a project version of kind "timeline").

Primary track = the picture, played clip after clip. Overlay tracks = logos, images, picture-in-picture.
Text track = titles, lower thirds, captions. Audio tracks = voice, music, sound effects."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

Position = Literal["top_left", "top_right", "bottom_left", "bottom_right", "center", "top", "bottom"]


class Transition(BaseModel):
    type: Literal["fade", "dissolve", "slideleft", "slideright", "slideup", "slidedown", "wipeleft", "wiperight",
                  "circleopen", "circleclose", "radial", "smoothleft", "smoothright", "fadeblack", "fadewhite"] = "fade"
    duration: float = Field(0.5, gt=0, le=3)


class Keyframe(BaseModel):
    """Value of one property at a time inside the clip (seconds from the clip's start)."""
    t: float = Field(ge=0)
    value: float


class Effect(BaseModel):
    type: Literal["look", "color", "speed", "stabilize", "denoise", "sharpen", "blur_region"]
    params: dict = Field(default_factory=dict)


class VisualClip(BaseModel):
    id: str
    type: Literal["video", "image", "color"] = "video"
    asset_id: str | None = None
    color: str = "#000000"
    gradient_to: str | None = None
    start: float = Field(ge=0, description="Where the clip starts on the timeline (seconds)")
    duration: float = Field(gt=0, le=3600)
    src_in: float = Field(0, ge=0, description="Where to start reading the source (seconds)")
    fit: Literal["fit", "fill"] = "fill"
    motion: Literal["zoom_in", "zoom_out", "pan_left", "pan_right", "none"] = "zoom_in"
    volume_db: float = 0.0
    mute: bool = False
    transition_in: Transition | None = None
    effects: list[Effect] = Field(default_factory=list)
    label: str | None = None

    @model_validator(mode="after")
    def _source(self):
        if self.type in ("video", "image") and not self.asset_id:
            raise ValueError(f"clip {self.id}: {self.type} clips need asset_id")
        return self


class OverlayClip(BaseModel):
    id: str
    asset_id: str
    start: float = Field(ge=0)
    duration: float = Field(gt=0)
    position: Position = "top_right"
    scale: float = Field(0.15, gt=0, le=1, description="Width as a fraction of the frame width")
    margin: float = Field(0.03, ge=0, le=0.3)
    opacity: float = Field(1.0, ge=0, le=1)
    fade: float = Field(0.3, ge=0, le=3)
    x_keyframes: list[Keyframe] = Field(default_factory=list, description="x as a fraction of frame width")
    y_keyframes: list[Keyframe] = Field(default_factory=list, description="y as a fraction of frame height")


class TextClip(BaseModel):
    id: str
    text: str = Field(min_length=1, max_length=500)
    start: float = Field(ge=0)
    duration: float = Field(gt=0)
    style: Literal["title", "subtitle", "lower_third", "caption", "cta"] = "title"
    position: Literal["top", "center", "bottom"] | None = None
    color: str = "#FFFFFF"
    outline_color: str = "#000000"
    box_color: str | None = None
    font: str | None = None
    size: int | None = Field(None, ge=10, le=300)
    animation: Literal["pop", "slide_up", "typewriter"] | None = None

    @field_validator("color", "outline_color", "box_color")
    @classmethod
    def _hex(cls, v):
        if v is not None and not (len(v) == 7 and v.startswith("#")):
            raise ValueError("colours are #RRGGBB")
        return v


class AudioClip(BaseModel):
    id: str
    asset_id: str
    role: Literal["voice", "music", "sfx"] = "music"
    start: float = Field(0, ge=0)
    duration: float | None = Field(None, gt=0)
    src_in: float = Field(0, ge=0)
    volume_db: float = Field(0.0, ge=-60, le=20)
    fade_in: float = Field(0, ge=0, le=10)
    fade_out: float = Field(0, ge=0, le=10)
    loop: bool = False


class Track(BaseModel):
    id: str
    kind: Literal["video", "overlay", "text", "audio"]
    muted: bool = False
    clips: list[VisualClip | OverlayClip | TextClip | AudioClip] = Field(default_factory=list)


class Timeline(BaseModel):
    version: int = 1
    width: int = Field(1920, ge=128, le=4096)
    height: int = Field(1080, ge=128, le=4096)
    fps: int = Field(30, ge=12, le=60)
    background: str = "#000000"
    duck_music_under_voice: bool = True
    music_db: float = -16.0
    target_lufs: float = -14.0
    font: str | None = None
    tracks: list[Track] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self):
        if self.width % 2 or self.height % 2:
            raise ValueError("width and height must be even numbers")
        ids: set[str] = set()
        kinds = {"video": VisualClip, "overlay": OverlayClip, "text": TextClip, "audio": AudioClip}
        primaries = [t for t in self.tracks if t.kind == "video"]
        if len(primaries) > 1:
            raise ValueError("only one primary video track is supported; put picture-in-picture on an overlay track")
        for t in self.tracks:
            want = kinds[t.kind]
            fixed = []
            for c in t.clips:
                if not isinstance(c, want):
                    c = want.model_validate(c.model_dump())
                if c.id in ids:
                    raise ValueError(f"duplicate clip id {c.id}")
                ids.add(c.id)
                fixed.append(c)
            t.clips = fixed
        for t in primaries:
            seq = sorted(t.clips, key=lambda c: c.start)
            for a, b in zip(seq, seq[1:]):
                overlap = a.start + a.duration - b.start
                allowed = b.transition_in.duration if b.transition_in else 0
                if overlap > allowed + 1e-3:
                    raise ValueError(f"clips {a.id} and {b.id} overlap on the video track")
        return self

    # ------------------------------------------------------------- helpers
    @property
    def duration(self) -> float:
        end = 0.0
        for t in self.tracks:
            for c in t.clips:
                d = getattr(c, "duration", None)
                if d:
                    end = max(end, c.start + d)
        return round(end, 3)

    def track(self, kind: str) -> list[Track]:
        return [t for t in self.tracks if t.kind == kind and not t.muted]

    def asset_ids(self) -> set[str]:
        return {c.asset_id for t in self.tracks for c in t.clips if getattr(c, "asset_id", None)}

    def shifted(self) -> "Timeline":
        return self
