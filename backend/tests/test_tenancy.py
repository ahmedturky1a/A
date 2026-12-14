from __future__ import annotations


def test_projects_and_media_are_isolated(make_user, media_files):
    a, b = make_user(), make_user()
    p = a.post("/projects", json={"name": "A", "project_type": "new_video"}).json()
    m = a.upload(media_files / "photo.jpg", "image", p["id"])
    assert b.get(f"/projects/{p['id']}").status_code == 404
    assert b.get(f"/media/{m['id']}").status_code == 404
    assert b.get(f"/media/{m['id']}/download-url").status_code == 404
    assert b.get("/projects").json()["total"] == 0
    # naming another tenant's organisation in the header is refused
    r = b.client.get("/api/v1/projects", headers={**b.h, "X-Org-Id": a.org_id})
    assert r.status_code == 403


def test_roles(make_user, media_files):
    owner, viewer = make_user(), make_user()
    me = viewer.get("/users/me").json()
    r = owner.post("/organizations/current/members", json={"email": me["email"], "role": "viewer"})
    assert r.status_code == 201
    hv = {"X-Org-Id": owner.org_id}
    v = viewer.client
    p = owner.post("/projects", json={"name": "Shared", "project_type": "new_video"}).json()
    assert v.get(f"/api/v1/projects/{p['id']}", headers={**viewer.h, **hv}).status_code == 200
    w = v.post("/api/v1/projects", json={"name": "x", "project_type": "new_video"}, headers={**viewer.h, **hv})
    assert w.status_code == 403 and w.json()["error"]["code"] == "forbidden"
    assert v.get("/api/v1/audit-logs", headers={**viewer.h, **hv}).status_code == 403
    assert owner.get("/audit-logs").json()["total"] >= 2
    assert owner.get("/admin/overview").status_code == 403    # platform admin only
