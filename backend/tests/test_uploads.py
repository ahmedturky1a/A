from __future__ import annotations

import hashlib
from urllib.parse import urlparse


def _put(client, url, data):
    u = urlparse(url)
    return client.put(u.path + "?" + u.query, content=data)


def test_resumable_multipart_upload(user, media_files, monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "upload_part_bytes", 64 * 1024)
    data = (media_files / "clip.mp4").read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    body = {"filename": "clip.mp4", "size_bytes": len(data), "mime": "video/mp4", "kind": "video", "sha256": sha}
    init = user.post("/media/upload/init", json=body, headers={"Idempotency-Key": "u1"}).json()
    again = user.post("/media/upload/init", json=body, headers={"Idempotency-Key": "u1"}).json()
    assert again["upload_session_id"] == init["upload_session_id"]
    n, size = init["total_parts"], init["part_size"]
    assert n >= 2
    parts = {p["number"]: p["url"] for p in init["parts"]}
    # send only the first part, as if the connection dropped
    assert _put(user.client, parts[1], data[:size]).status_code == 200
    st = user.get(f"/media/upload/{init['upload_session_id']}").json()
    assert st["received_parts"] == [1] and st["missing_parts"] == list(range(2, n + 1))
    r = user.post("/media/upload/complete", json={"upload_session_id": init["upload_session_id"]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "upload_incomplete"
    # resume: fresh URLs for the missing parts only
    urls = user.post(f"/media/upload/{init['upload_session_id']}/part-urls", json={"parts": st["missing_parts"]}).json()
    for p in urls:
        k = p["number"]
        assert _put(user.client, p["url"], data[(k - 1) * size:k * size]).status_code == 200
    asset = user.post("/media/upload/complete", json={"upload_session_id": init["upload_session_id"]}).json()
    assert asset["status"] == "ready" and asset["sha256"] == sha and asset["width"] == 640
    assert abs(asset["duration_seconds"] - 6) < 0.3
    # a second upload of the same bytes is recognised
    dup = user.post("/media/upload/init", json=body).json()
    assert dup["duplicate_of"] == asset["id"]
    # tampered part signature is refused
    bad = user.post("/media/upload/init", json={**body, "allow_duplicate": True}).json()
    url = bad["parts"][0]["url"].replace("sig=", "sig=0")
    assert _put(user.client, url, data[:size]).status_code in (401, 403)


def test_rejects_wrong_type_and_corrupt_files(user, media_files):
    r = user.post("/media/upload/init", json={"filename": "x.exe", "size_bytes": 10, "mime": "application/x-msdownload",
                                              "kind": "video"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "unsupported_file_type"
    r = user.post("/media/upload/direct", files={"file": ("fake.mp4", b"not a video at all", "video/mp4")},
                  data={"kind": "video"})
    assert r.status_code in (400, 422) and r.json()["error"]["code"] != "internal_error"


def test_s3_backend(env, monkeypatch, media_files):
    import boto3
    import requests
    from moto import mock_aws
    monkeypatch.setenv("CCS_STORAGE_BACKEND", "s3")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    from app.core.config import get_settings
    from app.modules.storage.backends import get_storage, reset_storage
    get_settings.cache_clear()
    reset_storage()
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=get_settings().s3_bucket)
        st = get_storage()
        data = (media_files / "photo.jpg").read_bytes()
        key = "tenants/t1/media/a1/photo.jpg"
        uid = st.create_multipart(key)
        r = requests.put(st.part_url(key, uid, 1), data=data)
        assert r.status_code == 200
        parts = st.list_parts(key, uid)
        assert [p.number for p in parts] == [1]
        st.complete_multipart(key, uid, parts)
        assert st.size(key) == len(data)
        assert "Signature=" in st.download_url(key, "photo.jpg")
        st.delete(key)
