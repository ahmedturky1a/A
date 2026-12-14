"""The production pipeline: thirteen persistent stages from upload to delivery.

Every stage writes its result into job.state, so a failed or cancelled job resumes at the stage that
stopped, and a revision (new music, new subtitles...) re-runs only the stages after the change."""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.agents.models import AgentRun
from app.modules.creative_orchestrator import planner
from app.modules.creative_orchestrator.schemas import CreativePlan, ReviewOut
from app.modules.jobs.pipeline import Pipeline, Stage, StageContext, register
from app.modules.media.service import get_asset, materialize, store_local_file
from app.modules.model_router import router_engine
from app.modules.projects.schemas import ProductionSettings
from app.modules.projects.service import add_version, get_project, latest_version
from app.modules.providers.base import ProviderError, ProviderTask
from app.modules.quality_control.engine import QASpec, run_qa
from app.modules.timeline import renderer
from app.modules.timeline.schemas import AudioClip, TextClip, Timeline, Track
from app.modules.video_processing import engine as E

PLATFORM_PRESETS = {
    "youtube": lambda s: "youtube_4k" if s.quality == "4k" else "youtube_1080p",
    "instagram": lambda s: "instagram_reel" if s.aspect_ratio == "9:16" else "instagram_feed",
    "tiktok": lambda s: "tiktok", "whatsapp": lambda s: "whatsapp", "web": lambda s: "web_720p",
    "broadcast": lambda s: "broadcast_1080p", "square": lambda s: "square",
}
RTL = ("ar", "fa", "ur", "he")


# ------------------------------------------------------------------ helpers
def _work(ctx: StageContext) -> Path:
    p = Path(get_settings().work_dir) / ctx.job.id
    p.mkdir(parents=True, exist_ok=True)
    return p


def _project(ctx: StageContext):
    return get_project(ctx.db, ctx.job.org_id, ctx.job.project_id)


def _settings(ctx: StageContext) -> ProductionSettings:
    return ProductionSettings.model_validate(ctx.params.get("settings") or _project(ctx).settings or {})


def _brand(ctx: StageContext):
    from app.modules.branding.models import BrandKit
    p = _project(ctx)
    if not p.brand_kit_id:
        return None
    b = ctx.db.get(BrandKit, p.brand_kit_id)
    return b if b is not None and b.org_id == p.org_id else None


def _agent(ctx: StageContext, agent: str, summary: str, output: dict | None = None, t0: float | None = None,
           status: str = "ok") -> None:
    ctx.db.add(AgentRun(org_id=ctx.job.org_id, project_id=ctx.job.project_id, job_id=ctx.job.id, agent=agent,
                        stage=ctx.stage.name, status=status, summary=summary[:500], output=output or {},
                        seconds=round(time.monotonic() - t0, 3) if t0 else 0.0))
    ctx.db.commit()


def _spend(ctx: StageContext):
    def add(credits: int) -> None:
        ctx.job.cost_credits = (ctx.job.cost_credits or 0) + int(credits)
        ctx.db.commit()
    return add


def _budget_left(ctx: StageContext) -> int | None:
    if not ctx.job.reserved_credits:
        return None
    return max(0, ctx.job.reserved_credits - (ctx.job.cost_credits or 0))


def _run(ctx: StageContext, task: ProviderTask, s: ProductionSettings):
    return router_engine.execute(ctx.db, task, org_id=ctx.job.org_id, tier=s.tier, budget_left=_budget_left(ctx),
                                 job_id=ctx.job.id, project_id=ctx.job.project_id, on_cost=_spend(ctx))


def current_timeline(ctx: StageContext) -> Timeline:
    for st in ("subtitles", "audio_processing", "editing"):
        tl = ctx.output_of(st).get("timeline")
        if tl:
            return Timeline.model_validate(tl)
    if ctx.params.get("timeline"):
        return Timeline.model_validate(ctx.params["timeline"])
    v = latest_version(ctx.db, ctx.job.project_id, "timeline")
    if v is None:
        raise AppError("This project has no timeline yet", code="no_timeline")
    return Timeline.model_validate(v.data)


def _resolver(ctx: StageContext):
    cache: dict[str, Path] = {}

    def resolve(asset_id: str) -> Path:
        if asset_id not in cache:
            cache[asset_id] = materialize(get_asset(ctx.db, ctx.job.org_id, asset_id))
        return cache[asset_id]
    return resolve


def _plan(ctx: StageContext) -> CreativePlan:
    return CreativePlan.model_validate(ctx.output_of("creative_planning")["plan"])


# ------------------------------------------------------------------ stages
def stage_upload(ctx: StageContext) -> dict:
    p = _project(ctx)
    media = planner.project_media(ctx.db, p)
    pending = [a.filename for a in media if a.status != "ready"]
    if pending:
        raise AppError("Some uploads have not finished", code="uploads_pending", details=pending)
    ctx.log(f"{len(media)} uploaded file(s) ready")
    return {"asset_ids": [a.id for a in media]}


def stage_validation(ctx: StageContext) -> dict:
    t0 = time.monotonic()
    s = _settings(ctx)
    p = _project(ctx)
    warnings = []
    if p.project_type in ("edit_existing", "auto_edit") and not ctx.output_of("upload").get("asset_ids"):
        raise AppError("Editing an existing video needs at least one uploaded video", code="missing_media")
    if p.project_type == "images_to_video" and not ctx.output_of("upload").get("asset_ids"):
        raise AppError("Images to video needs at least one uploaded image", code="missing_media")
    if s.voiceover and s.language != "en":
        cands = router_engine.candidates(ProviderTask(capability="speech.tts", text="x", language=s.language), s.tier)
        if not cands:
            warnings.append(f"No connected voice provider speaks '{s.language}'; the video will use on-screen text "
                            "instead of a voice-over. Install the free Piper voice (see README) or connect ElevenLabs to add one.")
    if p.project_type == "medical" and not s.medical_disclaimer:
        warnings.append("Medical project without a disclaimer: QA will flag it.")
    brand = _brand(ctx)
    if brand is not None and brand.logo_asset_id:
        get_asset(ctx.db, p.org_id, brand.logo_asset_id)
    for w in warnings:
        ctx.log(w, level="warn")
    _agent(ctx, "technical_qi", "Checked inputs and settings", {"warnings": warnings}, t0)
    return {"warnings": warnings}


def stage_analysis(ctx: StageContext) -> dict:
    t0 = time.monotonic()
    p = _project(ctx)
    media = planner.project_media(ctx.db, p)
    analysis = planner.analyze_media(media, _work(ctx) / "analysis")
    ctx.log(f"Analysed {len(media)} file(s)")
    _agent(ctx, "video_director", f"Analysed {len(media)} file(s): scene cuts, loudness, silences",
           {"assets": analysis["assets"]}, t0)
    return analysis


def stage_planning(ctx: StageContext) -> dict:
    t0 = time.monotonic()
    p = _project(ctx)
    s = _settings(ctx)
    approved = ctx.params.get("approved_plan")
    analysis = ctx.output_of("analysis") or {"assets": [], "frames": []}
    if approved:
        plan = planner.normalize_plan(CreativePlan.model_validate(approved), s, analysis)
        source, skills = "approved", []
    else:
        frames = [f for f in analysis.get("frames", []) if Path(f).exists()]
        plan, source, skills = planner.make_plan(ctx.db, p, s, {**analysis, "frames": frames}, brand=_brand(ctx),
                                                 instructions=ctx.params.get("instructions", ""), job_id=ctx.job.id,
                                                 on_cost=_spend(ctx))
        add_version(ctx.db, p, "plan", plan.model_dump(), note=f"source: {source}")
    add_version(ctx.db, p, "script", {"scenes": [{"narration": x.narration, "text": x.on_screen_text}
                                                 for x in plan.scenes]})
    add_version(ctx.db, p, "storyboard", {"scenes": [x.model_dump() for x in plan.scenes]})
    p.status = "producing"
    ctx.db.commit()
    _agent(ctx, "creative_director", f"Plan with {len(plan.scenes)} scenes ({source})", {"title": plan.title}, t0)
    return {"plan": plan.model_dump(), "source": source, "skills": skills}


def _split_lines(text: str, limit: int = 42) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > limit:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return lines


def stage_assets(ctx: StageContext) -> dict:
    p = _project(ctx)
    s = _settings(ctx)
    plan = _plan(ctx)
    brand = _brand(ctx)
    w, h = planner.dimensions(s)
    work = _work(ctx) / "gen"
    work.mkdir(parents=True, exist_ok=True)
    scene_assets: dict[str, str] = {}
    baked: list[str] = []
    providers_used: dict[str, str] = {}
    colors = (brand.colors if brand is not None else {}) or {}
    logo = None
    if brand is not None and brand.logo_asset_id:
        logo = str(materialize(get_asset(ctx.db, p.org_id, brand.logo_asset_id)))
    n = len(plan.scenes)
    for i, sc in enumerate(plan.scenes):
        if sc.visual_source not in ("generate", "graphic"):
            continue
        t0 = time.monotonic()
        ctx.progress(0.7 * i / n, f"Making visual for scene {i + 1}")
        lines = []
        if sc.on_screen_text and sc.visual_source == "graphic":
            style = {"none": "title", "title": "title", "lower_third": "lower_third", "cta": "cta",
                     "kinetic": "kinetic"}[sc.text_style]
            lines = [{"text": sc.on_screen_text, "start": 0.2, "end": round(max(0.6, sc.duration - 0.2), 2),
                      "style": style}]
        task = ProviderTask(capability="video.text_to_video", prompt=sc.visual_prompt or sc.on_screen_text,
                            text=sc.on_screen_text, duration=sc.duration, width=w, height=h, aspect=s.aspect_ratio,
                            fps=s.fps, language=s.language, style=s.style, out_dir=work,
                            inputs={"lines": lines, "colors": {"background": colors.get("primary", "#0F172A"),
                                                               "background_to": colors.get("secondary", "#1E3A8A"),
                                                               "text": colors.get("text", "#FFFFFF"),
                                                               "accent": colors.get("accent", "#F59E0B")},
                                    "logo": logo if sc.text_style == "cta" else None})
        res = _run(ctx, task, s)
        a = store_local_file(ctx.db, org_id=p.org_id, path=res.files[0], kind="video",
                             filename=f"scene{i + 1}_{res.provider}.mp4", project_id=p.id,
                             meta={"scene": i, "provider": res.provider, "model": res.model})
        scene_assets[str(i)] = a.id
        providers_used[str(i)] = res.provider
        if res.provider in ("remotion", "hyperframes") and lines:
            baked.append(str(i))
        ctx.db.commit()
        _agent(ctx, "motion_graphics" if sc.visual_source == "graphic" else "video_director",
               f"Scene {i + 1} visual by {res.provider}/{res.model}", {"asset_id": a.id}, t0)
    voice, voice_note = [], None
    if s.voiceover and any(sc.narration for sc in plan.scenes):
        t0 = time.monotonic()
        for i, sc in enumerate(plan.scenes):
            if not sc.narration.strip():
                continue
            ctx.progress(0.7 + 0.3 * i / n, f"Recording voice-over for scene {i + 1}")
            task = ProviderTask(capability="speech.tts", text=sc.narration, language=s.language, out_dir=work,
                                inputs={"voice_id": s.voice_id} if s.voice_id else {})
            try:
                res = _run(ctx, task, s)
            except AppError as e:
                if e.code != "no_provider":
                    raise
                voice_note = (f"No connected voice provider speaks '{s.language}', so the narration is shown as "
                              "subtitles. Install the free Piper voice (see README) or connect ElevenLabs for a voice-over.")
                ctx.log(voice_note, level="warn")
                voice = []
                break
            dur = E.probe(res.files[0])["duration"] or 0
            a = store_local_file(ctx.db, org_id=p.org_id, path=res.files[0], kind="audio",
                                 filename=f"voice_scene{i + 1}{res.files[0].suffix}", project_id=p.id,
                                 meta={"scene": i, "provider": res.provider})
            voice.append({"scene": i, "asset_id": a.id, "duration": round(dur, 3), "text": sc.narration})
            ctx.db.commit()
        _agent(ctx, "voiceover", voice_note or f"Recorded {len(voice)} voice line(s)", {"lines": len(voice)}, t0,
               status="skipped" if voice_note else "ok")
    return {"scene_assets": scene_assets, "baked_text": baked, "providers": providers_used, "voice": voice,
            "voice_note": voice_note}


def stage_video_processing(ctx: StageContext) -> dict:
    """Fits each scene to its sources: a scene is lengthened to hold its voice line, and uploaded clips
    are kept inside the footage that exists."""
    t0 = time.monotonic()
    plan = _plan(ctx)
    gen = ctx.output_of("asset_generation")
    changes = []
    by_scene = {v["scene"]: v for v in gen.get("voice", [])}
    for i, sc in enumerate(plan.scenes):
        v = by_scene.get(i)
        if v and v["duration"] + 0.5 > sc.duration:
            new = round(v["duration"] + 0.6, 2)
            if sc.visual_source == "upload" and sc.asset_id:
                a = get_asset(ctx.db, ctx.job.org_id, sc.asset_id)
                room = (a.duration_seconds or new) - sc.src_in
                if room < new:
                    sc.src_in = max(0.0, (a.duration_seconds or new) - new)
                    room = (a.duration_seconds or new) - sc.src_in
                new = min(new, round(room, 2))
            changes.append({"scene": i, "from": sc.duration, "to": new, "why": "voice-over length"})
            sc.duration = new
    _agent(ctx, "video_editor", f"Adjusted {len(changes)} scene length(s)", {"changes": changes}, t0)
    return {"plan": plan.model_dump(), "changes": changes}


def stage_editing(ctx: StageContext) -> dict:
    t0 = time.monotonic()
    p = _project(ctx)
    s = _settings(ctx)
    plan = CreativePlan.model_validate(ctx.output_of("video_processing").get("plan") or _plan(ctx).model_dump())
    gen = ctx.output_of("asset_generation")
    tl = planner.plan_to_timeline(plan, s, scene_assets=gen.get("scene_assets", {}),
                                  baked_text=set(gen.get("baked_text", [])), voice=gen.get("voice", []),
                                  brand=_brand(ctx))
    v = add_version(ctx.db, p, "timeline", tl.model_dump(), note="edit")
    ctx.db.commit()
    _agent(ctx, "video_editor", f"Timeline {tl.duration}s with {sum(len(t.clips) for t in tl.tracks)} clips",
           {"version": v.version_no}, t0)
    return {"timeline": tl.model_dump(), "version_no": v.version_no}


def stage_audio(ctx: StageContext) -> dict:
    t0 = time.monotonic()
    p = _project(ctx)
    s = _settings(ctx)
    tl = Timeline.model_validate(ctx.output_of("editing")["timeline"])
    music_id = None
    if s.music:
        plan = _plan(ctx)
        task = ProviderTask(capability="music.generate", duration=tl.duration, style=s.music_mood,
                            out_dir=_work(ctx), inputs={"mood": s.music_mood or plan.music_mood,
                                                        "seed": int(ctx.params.get("music_seed", 7))})
        res = _run(ctx, task, s)
        a = store_local_file(ctx.db, org_id=p.org_id, path=res.files[0], kind="music",
                             filename=f"music_{s.music_mood}{res.files[0].suffix}", project_id=p.id,
                             meta={"provider": res.provider, "mood": s.music_mood})
        music_id = a.id
        tl.tracks.append(Track(id="music", kind="audio", clips=[
            AudioClip(id="music", asset_id=a.id, role="music", start=0, duration=tl.duration, fade_in=1.0,
                      fade_out=min(2.0, tl.duration / 4))]))
        ctx.db.commit()
    _agent(ctx, "audio_engineer", f"Music {'added' if music_id else 'off'}; voice ducking and -14 LUFS target",
           {"music_asset_id": music_id}, t0)
    return {"timeline": tl.model_dump(), "music_asset_id": music_id}


def _cues(ctx: StageContext, tl: Timeline, plan: CreativePlan) -> list[tuple[float, float, str]]:
    gen = ctx.output_of("asset_generation")
    starts = {c.id: c.start for t in tl.track("video") for c in t.clips}
    cues = []
    voiced = {v["scene"]: v for v in gen.get("voice", [])}
    for i, sc in enumerate(plan.scenes):
        if not sc.narration.strip():
            continue
        s0 = starts.get(f"v{i}", 0.0) + 0.2
        length = voiced[i]["duration"] if i in voiced else max(1.0, sc.duration - 0.4)
        chunks = _split_lines(sc.narration)
        total_chars = sum(len(c) for c in chunks) or 1
        t = s0
        for c in chunks:
            d = max(0.8, length * len(c) / total_chars)
            cues.append((round(t, 3), round(t + d, 3), c))
            t += d
    return cues


def stage_subtitles(ctx: StageContext) -> dict:
    t0 = time.monotonic()
    p = _project(ctx)
    s = _settings(ctx)
    tl = Timeline.model_validate(ctx.output_of("audio_processing").get("timeline") or ctx.output_of("editing")["timeline"])
    plan = CreativePlan.model_validate(ctx.output_of("video_processing").get("plan") or _plan(ctx).model_dump())
    gen = ctx.output_of("asset_generation")
    show = s.subtitles or (s.voiceover and not gen.get("voice") and any(x.narration for x in plan.scenes))
    if not show:
        return {"timeline": tl.model_dump(), "cues": []}
    cues = _cues(ctx, tl, plan)
    srt = E.write_srt(cues, _work(ctx) / "subtitles.srt")
    a = store_local_file(ctx.db, org_id=p.org_id, path=srt, kind="subtitle", filename=f"subtitles_{s.language}.srt",
                         project_id=p.id)
    if s.subtitle_mode in ("burn", "both") or not gen.get("voice"):
        style = (_brand(ctx).subtitle_style if _brand(ctx) is not None else {}) or {}
        tl.tracks.append(Track(id="subs", kind="text", clips=[
            TextClip(id=f"sub{k}", text=c, start=a0, duration=round(b0 - a0, 3), style="subtitle",
                     color=style.get("color", "#FFFFFF"), box_color=style.get("box_color", "#000000"))
            for k, (a0, b0, c) in enumerate(cues)]))
    v = add_version(ctx.db, p, "subtitles", {"language": s.language, "cues": cues, "srt_asset_id": a.id})
    ctx.db.commit()
    _agent(ctx, "subtitle", f"{len(cues)} subtitle lines ({s.subtitle_mode})", {"version": v.version_no}, t0)
    return {"timeline": tl.model_dump(), "cues": cues, "srt_asset_id": a.id}


def stage_rendering(ctx: StageContext) -> dict:
    t0 = time.monotonic()
    p = _project(ctx)
    tl = current_timeline(ctx)
    out = _work(ctx) / "master.mp4"
    renderer.render(tl, _resolver(ctx), out, lambda f, m: ctx.progress(f * 0.98, m), work_dir=_work(ctx))
    a = store_local_file(ctx.db, org_id=p.org_id, path=out, kind="video", filename=f"{_safe(p.name)}_master.mp4",
                         project_id=p.id, source="render", meta={"job_id": ctx.job.id})
    ctx.db.commit()
    _agent(ctx, "video_editor", f"Rendered master {a.duration_seconds}s", {"asset_id": a.id}, t0)
    return {"master_asset_id": a.id, "duration": a.duration_seconds, "timeline": tl.model_dump()}


def _safe(name: str) -> str:
    return re.sub(r"[^\w\-]+", "_", name, flags=re.UNICODE).strip("_")[:60] or "video"


def stage_qa(ctx: StageContext) -> dict:
    t0 = time.monotonic()
    p = _project(ctx)
    s = _settings(ctx)
    tl = Timeline.model_validate(ctx.output_of("rendering")["timeline"])
    master = materialize(get_asset(ctx.db, p.org_id, ctx.output_of("rendering")["master_asset_id"]))
    texts = [c.text for t in tl.track("text") for c in t.clips if getattr(c, "text", None)]
    cues = [tuple(c) for c in ctx.output_of("subtitles").get("cues", [])]
    voiced = bool(ctx.output_of("asset_generation").get("voice"))
    spec = QASpec(width=tl.width, height=tl.height, fps=tl.fps, duration=tl.duration, target_lufs=tl.target_lufs,
                  expect_audio=True, expect_voice=voiced, texts=texts, cues=cues,
                  medical=p.project_type == "medical", font=tl.font)

    def review(frames: list[Path]) -> dict:
        task = ProviderTask(capability="llm.review", schema=ReviewOut, language=s.language,
                            prompt=(f"Review these frames from a {p.project_type} video for: {p.request_text[:1500]}\n"
                                    "Score 0-10 for how well it serves the request, readability of text, framing and "
                                    "brand consistency. List concrete issues. Do not judge facts you cannot see."),
                            inputs={"images": [str(f) for f in frames]})
        res = _run(ctx, task, s)
        d = res.data if isinstance(res.data, ReviewOut) else ReviewOut.model_validate(res.data)
        return d.model_dump()

    has_reviewer = bool(router_engine.candidates(ProviderTask(capability="llm.review"), s.tier))
    work = _work(ctx) / "qa"
    work.mkdir(exist_ok=True)
    final, report = run_qa(master, spec, work, review if has_reviewer else None)
    asset_id = ctx.output_of("rendering")["master_asset_id"]
    if final != master:
        a = store_local_file(ctx.db, org_id=p.org_id, path=final, kind="video",
                             filename=f"{_safe(p.name)}_master_fixed.mp4", project_id=p.id, source="render",
                             meta={"job_id": ctx.job.id, "fixes": report["fixes"]})
        asset_id = a.id
    v = add_version(ctx.db, p, "quality_report", report, note="passed" if report["passed"] else "failed")
    ctx.db.commit()
    _agent(ctx, "technical_qi", f"QA {'passed' if report['passed'] else 'failed'}: {report['summary']}",
           {"version": v.version_no}, t0, status="ok" if report["passed"] else "failed")
    if not report["passed"]:
        raise AppError("The video did not pass quality control", code="quality_failed",
                       details={"blocking": report["blocking_failures"], "report_version": v.version_no})
    return {"asset_id": asset_id, "summary": report["summary"], "fixes": report["fixes"]}


def stage_export(ctx: StageContext) -> dict:
    t0 = time.monotonic()
    p = _project(ctx)
    s = _settings(ctx)
    src = materialize(get_asset(ctx.db, p.org_id, ctx.output_of("qa")["asset_id"]))
    srt_id = ctx.output_of("subtitles").get("srt_asset_id")
    exports, seen = [], set()
    plats = [x for x in s.platforms if x in PLATFORM_PRESETS] or ["youtube"]
    for k, plat in enumerate(plats):
        preset = PLATFORM_PRESETS[plat](s)
        if preset in seen:
            continue
        seen.add(preset)
        ctx.progress(k / len(plats), f"Exporting for {plat}")
        out = _work(ctx) / f"export_{preset}.mp4"
        E.export(src, out, preset, fit="fit")
        if srt_id and s.subtitle_mode in ("soft", "both"):
            srt = materialize(get_asset(ctx.db, p.org_id, srt_id))
            soft = _work(ctx) / f"export_{preset}_subs.mp4"
            E.mux_soft_subtitles(out, srt, soft, language="ara" if s.language == "ar" else s.language)
            out = soft
        a = store_local_file(ctx.db, org_id=p.org_id, path=out, kind="deliverable", filename=f"{_safe(p.name)}_{preset}.mp4",
                             project_id=p.id, source="render", meta={"preset": preset, "platform": plat,
                                                                     "deliverable": True, "job_id": ctx.job.id})
        exports.append({"platform": plat, "preset": preset, "asset_id": a.id, "size_bytes": a.size_bytes})
        ctx.db.commit()
    _agent(ctx, "technical_qi", f"Exported {len(exports)} file(s)", {"exports": exports}, t0)
    return {"exports": exports}


def stage_delivery(ctx: StageContext) -> dict:
    p = _project(ctx)
    exports = ctx.output_of("export").get("exports", [])
    master_id = ctx.output_of("qa")["asset_id"]
    thumb = _work(ctx) / "thumbnail.jpg"
    E.thumbnail(materialize(get_asset(ctx.db, p.org_id, master_id)), thumb)
    t = store_local_file(ctx.db, org_id=p.org_id, path=thumb, kind="image", filename=f"{_safe(p.name)}_thumbnail.jpg",
                         project_id=p.id, source="render", meta={"deliverable": True})
    result = {"master_asset_id": master_id, "exports": exports, "thumbnail_asset_id": t.id,
              "cost_credits": ctx.job.cost_credits, "warnings": [w for w in [ctx.output_of("asset_generation")
                                                                             .get("voice_note")] if w]}
    add_version(ctx.db, p, "render", result, note=f"job {ctx.job.id}")
    p.status = "completed"
    ctx.job.result = result
    ctx.db.commit()
    shutil.rmtree(_work(ctx) / "gen", ignore_errors=True)
    return result


STAGES = [
    Stage("upload", "Upload", 0.02, stage_upload),
    Stage("validation", "Validation", 0.02, stage_validation),
    Stage("analysis", "Analyzing", 0.06, stage_analysis),
    Stage("creative_planning", "Planning", 0.08, stage_planning, retries=2),
    Stage("asset_generation", "Generating", 0.2, stage_assets, retries=2),
    Stage("video_processing", "Processing video", 0.03, stage_video_processing),
    Stage("editing", "Editing", 0.04, stage_editing),
    Stage("audio_processing", "Audio Processing", 0.05, stage_audio),
    Stage("subtitles", "Subtitles", 0.03, stage_subtitles),
    Stage("rendering", "Rendering", 0.25, stage_rendering, retries=1),
    Stage("qa", "Quality Control", 0.1, stage_qa),
    Stage("export", "Exporting", 0.1, stage_export),
    Stage("delivery", "Delivery", 0.02, stage_delivery),
]
register(Pipeline("produce", STAGES))
# Professional mode: the client edits the timeline themselves and only renders.
register(Pipeline("render", [s for s in STAGES if s.name in ("rendering", "qa", "export", "delivery")]))
