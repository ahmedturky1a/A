"""Continue without an account: a guest gets a working account at once and can save it later."""
from __future__ import annotations

API = "/api/v1"


def _h(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def test_guest_can_start_and_use_the_app(client):
    r = client.post(f"{API}/auth/guest", json={"locale": "ar"})
    assert r.status_code == 201, r.text
    tokens = r.json()
    me = client.get(f"{API}/users/me", headers=_h(tokens)).json()
    assert me["is_guest"] is True
    assert me["memberships"] and me["memberships"][0]["role"] == "owner"
    org = client.get(f"{API}/organizations/current", headers=_h(tokens))
    assert org.status_code == 200
    p = client.post(f"{API}/projects", headers={**_h(tokens), "X-Org-Id": org.json()["id"]},
                    json={"name": "تجربة"})
    assert p.status_code in (200, 201), p.text
    # A body is optional.
    assert client.post(f"{API}/auth/guest").status_code == 201


def test_guest_refresh_keeps_working(client):
    tokens = client.post(f"{API}/auth/guest").json()
    r = client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r.status_code == 200


def test_guest_upgrade_to_a_real_account(client):
    tokens = client.post(f"{API}/auth/guest").json()
    r = client.post(f"{API}/auth/guest/upgrade", headers=_h(tokens),
                    json={"email": "Saved@Example.com", "password": "Str0ng-pass!", "full_name": "أحمد"})
    assert r.status_code == 204, r.text
    me = client.get(f"{API}/users/me", headers=_h(tokens)).json()
    assert me["is_guest"] is False and me["email"] == "saved@example.com" and me["full_name"] == "أحمد"
    login = client.post(f"{API}/auth/login", json={"email": "saved@example.com", "password": "Str0ng-pass!"})
    assert login.status_code == 200
    again = client.post(f"{API}/auth/guest/upgrade", headers=_h(tokens),
                        json={"email": "other@example.com", "password": "Str0ng-pass!"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "not_guest"


def test_guest_upgrade_rejects_a_taken_email(client):
    client.post(f"{API}/auth/register", json={"email": "taken@example.com", "password": "Str0ng-pass!"})
    tokens = client.post(f"{API}/auth/guest").json()
    r = client.post(f"{API}/auth/guest/upgrade", headers=_h(tokens),
                    json={"email": "taken@example.com", "password": "Str0ng-pass!"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_taken"


def test_guest_upgrade_needs_a_session(client):
    r = client.post(f"{API}/auth/guest/upgrade", json={"email": "x@example.com", "password": "Str0ng-pass!"})
    assert r.status_code == 401
