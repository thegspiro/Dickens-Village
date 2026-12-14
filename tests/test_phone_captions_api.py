"""Phone app caption editing: PATCH /api/v1/photos/<id> and a caption sent with an upload."""

from __future__ import annotations

import uuid

import pytest

from tests.conftest import csrf, png_bytes


@pytest.fixture
def api(logged_in):
    token = logged_in.get("/api/v1/session").get_json()["csrf_token"]

    def call(method, path, **kwargs):
        headers = {"X-CSRF-Token": token, **kwargs.pop("headers", {})}
        return logged_in.open(path, method=method, headers=headers, **kwargs)

    return call


@pytest.fixture
def photo(logged_in, fake_repo):
    logged_in.post("/items/new", data={"category": "building", "name": "Mill", "csrf_token": csrf(logged_in)})
    item_id = next(iter(fake_repo.items))
    return fake_repo.add_photo(item_id, "a" * 32 + ".jpg", "a.jpg")


def test_change_a_caption(api, fake_repo, photo):
    resp = api("PATCH", f"/api/v1/photos/{photo}", json={"base": None, "caption": "  Front,   lamp lit "})
    assert resp.status_code == 200
    assert resp.get_json()["photo"]["caption"] == "Front, lamp lit"
    assert fake_repo.photos[photo]["caption"] == "Front, lamp lit"
    # clear it again, starting from what the server has
    resp = api("PATCH", f"/api/v1/photos/{photo}", json={"base": "Front, lamp lit", "caption": ""})
    assert resp.status_code == 200 and fake_repo.photos[photo]["caption"] is None


def test_a_caption_changed_elsewhere_is_a_conflict(api, fake_repo, photo):
    fake_repo.set_photo_caption(photo, "Set on the website")
    resp = api("PATCH", f"/api/v1/photos/{photo}", json={"base": None, "caption": "From the phone"})
    assert resp.status_code == 409
    assert resp.get_json()["photo"]["caption"] == "Set on the website"
    assert fake_repo.photos[photo]["caption"] == "Set on the website"  # nothing overwritten


def test_sending_the_same_caption_again_is_fine(api, fake_repo, photo):
    fake_repo.set_photo_caption(photo, "Front")
    resp = api("PATCH", f"/api/v1/photos/{photo}", json={"base": None, "caption": "Front"})  # a lost reply, retried
    assert resp.status_code == 200 and resp.get_json()["photo"]["caption"] == "Front"


@pytest.mark.parametrize("body, status", [
    ({"caption": "x"}, 400),
    ({"base": None}, 400),
    ({"base": 5, "caption": "x"}, 400),
    ({"base": None, "caption": ["x"]}, 400),
    ({"base": None, "caption": "x" * 301}, 422),
])
def test_bad_requests(api, fake_repo, photo, body, status):
    assert api("PATCH", f"/api/v1/photos/{photo}", json=body).status_code == status
    assert fake_repo.photos[photo]["caption"] is None


def test_missing_photo_login_and_csrf(api, logged_in, client, photo, app):
    assert api("PATCH", "/api/v1/photos/999", json={"base": None, "caption": "x"}).status_code == 404
    assert logged_in.patch(f"/api/v1/photos/{photo}", json={"base": None, "caption": "x"}).status_code == 403
    assert app.test_client().patch(f"/api/v1/photos/{photo}", json={"base": None, "caption": "x"}).status_code == 401


def test_caption_sent_with_an_upload(api, logged_in, fake_repo, photo):
    item_id = next(iter(fake_repo.items))
    cu = str(uuid.uuid4())
    resp = api("POST", f"/api/v1/items/{item_id}/photos", data={
        "client_uuid": cu, "caption": " Back view ", "photo": (png_bytes(), "b.png")},
        content_type="multipart/form-data")
    assert resp.status_code == 201
    assert resp.get_json()["photo"] == {"id": resp.get_json()["photo"]["id"], "client_uuid": cu, "caption": "Back view"}
    # a retry returns what the first attempt stored, caption included
    again = api("POST", f"/api/v1/items/{item_id}/photos", data={
        "client_uuid": cu, "caption": "Changed meanwhile", "photo": (png_bytes(), "b.png")},
        content_type="multipart/form-data")
    assert again.status_code == 200 and again.get_json()["photo"]["caption"] == "Back view"
    # uploads from phones that don't send a caption work as before
    plain = api("POST", f"/api/v1/items/{item_id}/photos", data={
        "client_uuid": str(uuid.uuid4()), "photo": (png_bytes(), "c.png")}, content_type="multipart/form-data")
    assert plain.status_code == 201 and plain.get_json()["photo"]["caption"] is None
    bad = api("POST", f"/api/v1/items/{item_id}/photos", data={
        "client_uuid": str(uuid.uuid4()), "caption": "x" * 301, "photo": (png_bytes(), "d.png")},
        content_type="multipart/form-data")
    assert bad.status_code == 422
