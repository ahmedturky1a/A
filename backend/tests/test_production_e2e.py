"""A full production through the API with local providers: upload → plan → approve → 13 stages → deliverables."""
from __future__ import annotations

from app.modules.video_processing import engine as E


def _project(user, **settings):
    body = {"name": "عيادة الابتسامة", "project_type": "advertisement",
            "request_text": "إعلان لعيادة أسنان. ابتسامتك تبدأ من هنا. فريق متخصص وأجهزة حديثة. احجز موعدك الآن.",
            "settings": {"duration_seconds": 12, "aspect_ratio": "16:9", "quality": "720p", "language": "ar",
                         "voiceover": True, "subtitles": True, "music": True, "platforms": ["youtube", "whatsapp"],
                         **settings}}
    r = user.post("/projects", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_full_production(user, media_files):
    p = _project(user)
    user.upload(media_files / "clip.mp4", "video", p["id"])
    user.upload(media_files / "photo.jpg", "image", p["id"])

    r = user.post(f"/projects/{p['id']}/plan", json={})
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["source"] == "rules"            # Claude is not configured in tests
    assert plan["plan"]["scenes"][0]["visual_source"] == "upload"
    assert any(a["id"] == "creative_director" for a in plan["agents"])
    assert plan["estimate"]["credits"] > 0

    assert user.post(f"/projects/{p['id']}/plan/approve").status_code == 201
    r = user.post(f"/projects/{p['id']}/produce", json={}, headers={"Idempotency-Key": "k1"})
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    # the same key does not start (or pay for) a second job
    assert user.post(f"/projects/{p['id']}/produce", json={}, headers={"Idempotency-Key": "k1"}).json()["id"] == job_id

    job = user.get(f"/jobs/{job_id}").json()
    assert job["status"] == "succeeded", job.get("error")
    assert [s["status"] for s in job["stages"]] == ["succeeded"] * 13
    res = job["result"]
    assert {e["preset"] for e in res["exports"]} == {"youtube_1080p", "whatsapp"}
    from app.modules.providers.free_local import PiperSpeechProvider
    if PiperSpeechProvider().is_configured():
        # the free Arabic voice (Piper) reads the narration, so nothing is missing
        assert not any("ElevenLabs" in w for w in res["warnings"])
    else:
        # no voice engine at all: the job says so and shows the narration as subtitles instead
        assert res["warnings"] and "ElevenLabs" in res["warnings"][0]

    dl = user.get(f"/projects/{p['id']}/deliverables").json()
    assert {d["meta"]["preset"] for d in dl} == {"youtube_1080p", "whatsapp"}
    assert all(d["kind"] == "deliverable" and d["width"] for d in dl)
    master = user.get(f"/media/{res['master_asset_id']}").json()
    assert abs(master["duration_seconds"] - 12) < 2.5
    assert master["width"] == 1280 and master["height"] == 720

    from app.core.db import SessionLocal
    from app.modules.media.models import MediaAsset
    from app.modules.media.service import materialize
    db = SessionLocal()
    path = materialize(db.get(MediaAsset, res["exports"][0]["asset_id"]))
    loud = E.loudness(path)
    assert -16.5 < loud["integrated_lufs"] < -11.5
    db.close()

    mem = user.get(f"/projects/{p['id']}/memory").json()
    for kind in ("plan", "script", "storyboard", "timeline", "subtitles", "quality_report", "render"):
        assert kind in mem["latest"], kind
    assert mem["latest"]["quality_report"]["data"]["passed"] is True
    runs = user.get("/agents/runs", params={"job_id": job_id}).json()
    assert {"creative_director", "video_editor", "technical_qi"} <= {r["agent"] for r in runs}

    # change only the music: planning and scene generation are reused, not paid for again
    r = user.post(f"/projects/{p['id']}/revise", json={"from_stage": "audio_processing",
                                                       "settings_patch": {"music_mood": "upbeat"}})
    assert r.status_code == 202, r.text
    j2 = user.get(f"/jobs/{r.json()['id']}").json()
    assert j2["status"] == "succeeded", j2.get("error")
    st = {s["name"]: s["status"] for s in j2["stages"]}
    assert st["creative_planning"] == "skipped" and st["asset_generation"] == "skipped"
    assert st["audio_processing"] == "succeeded"
    assert j2["result"]["master_asset_id"] != res["master_asset_id"]

    dash = user.get("/analytics/dashboard").json()
    assert dash["projects"]["completed"] == 1 and dash["production_minutes"] > 0.3


def test_professional_render_from_edited_timeline(user, media_files):
    p = _project(user, voiceover=False, subtitles=False, music=False, platforms=["web"])
    clip = user.upload(media_files / "clip.mp4", "video", p["id"])
    tl = {"width": 1280, "height": 720, "fps": 30, "tracks": [
        {"id": "v", "kind": "video", "clips": [
            {"id": "a", "type": "video", "asset_id": clip["id"], "start": 0, "duration": 3},
            {"id": "b", "type": "color", "color": "#1E3A8A", "start": 2.5, "duration": 2,
             "transition_in": {"type": "fade", "duration": 0.5}}]},
        {"id": "t", "kind": "text", "clips": [{"id": "x", "text": "مرحبا بكم", "start": 0.5, "duration": 2}]}]}
    assert user.put(f"/projects/{p['id']}/timeline", json=tl).status_code == 201
    r = user.post(f"/projects/{p['id']}/render")
    assert r.status_code == 202, r.text
    job = user.get(f"/jobs/{r.json()['id']}").json()
    assert job["status"] == "succeeded", job.get("error")
    assert [s["name"] for s in job["stages"]] == ["rendering", "qa", "export", "delivery"]
    assert job["result"]["exports"][0]["preset"] == "web_720p"


def test_timeline_cannot_use_another_orgs_media(make_user, media_files):
    a, b = make_user(), make_user()
    asset = a.upload(media_files / "photo.jpg", "image")
    p = _project(b)
    tl = {"tracks": [{"id": "v", "kind": "video", "clips": [
        {"id": "a", "type": "image", "asset_id": asset["id"], "start": 0, "duration": 2}]}]}
    assert b.put(f"/projects/{p['id']}/timeline", json=tl).status_code == 404
