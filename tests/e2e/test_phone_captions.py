"""Phone app: edit photo captions, offline too; they sync, and a clash with another device is the person's choice."""

from __future__ import annotations

from playwright.sync_api import expect

from .conftest import add_piece, api_snapshot, login
from .test_phone import back_online, go_offline, open_app_and_sync


def upload_on_website(page, item_id, image):
    page.goto(f"/items/{item_id}")
    page.set_input_files("#photo", str(image))
    page.click('#photos button:has-text("Upload")')
    expect(page.locator(".flash-success")).to_contain_text("Added 1 photo.")
    return int(page.locator("#photos [data-gallery] .photo").first.get_attribute("data-photo-id"))


def server_caption(page, item_id, photo_id):
    piece = {i["id"]: i for i in api_snapshot(page)["items"]}[item_id]
    return {p["id"]: p["caption"] for p in piece["photos"]}.get(photo_id)


def wait_for_caption(page, item_id, photo_id, caption):
    for _ in range(100):
        if server_caption(page, item_id, photo_id) == caption:
            return
        page.wait_for_timeout(200)
    raise AssertionError(f"caption is {server_caption(page, item_id, photo_id)!r}, wanted {caption!r}")


def edit_caption(page, text):
    page.locator(".photos .caption-edit-open").first.click()
    page.locator(".caption-form input").fill(text)
    page.locator('.caption-form button:has-text("Save")').click()


def test_edit_a_caption_offline_and_it_syncs(phone, tag, images):
    ctx, page, errors = phone
    item_id = add_piece(page, f"Caption {tag}")
    photo_id = upload_on_website(page, item_id, images["house-red.jpg"])
    open_app_and_sync(page)
    go_offline(ctx, page)
    page.goto(f"/app#/piece/s-{item_id}")
    expect(page.locator(".photos .caption-edit-open")).to_have_text("Add caption")
    edit_caption(page, f"Front, lamp lit {tag}")
    expect(page.locator(".photos figcaption")).to_have_text(f"Front, lamp lit {tag}")
    expect(page.locator(".caption-note")).to_have_text("Caption not synced yet")
    expect(page.locator("#sync-pill")).to_contain_text("1 waiting")
    back_online(ctx, page)
    wait_for_caption(page, item_id, photo_id, f"Front, lamp lit {tag}")
    expect(page.locator("#sync-pill")).to_contain_text("All synced", timeout=30_000)
    page.goto(f"/items/{item_id}")
    expect(page.locator("#photos figcaption")).to_have_text(f"Front, lamp lit {tag}")
    assert errors == []


def test_a_caption_changed_on_both_sides_is_the_persons_choice(phone, make_context, tag, images):
    ctx, page, errors = phone
    _, desk, _ = make_context()
    login(desk)
    item_id = add_piece(desk, f"Caption clash {tag}")
    photo_id = upload_on_website(desk, item_id, images["house-red.jpg"])
    open_app_and_sync(page)
    # The phone shows the photo once while online, so its thumbnail is cached for offline use. A
    # thumbnail the phone has never shown can't load offline ("Shows when online"; net::ERR_FAILED).
    page.goto(f"/app#/piece/s-{item_id}")
    thumb = page.locator(f'.photos img[src="/photos/{photo_id}/thumb"]')
    expect(thumb).to_have_js_property("complete", True)
    assert thumb.evaluate("img => img.naturalWidth") > 0  # loaded, so the service worker has cached it
    go_offline(ctx, page)
    page.goto(f"/app#/piece/s-{item_id}")
    edit_caption(page, "From the phone")
    desk.goto(f"/items/{item_id}")
    desk.locator("#photos .photo-tools summary").first.click()
    desk.locator("#photos input[name=caption]").first.fill("From the website")
    desk.locator('#photos button:has-text("Save caption")').first.click()
    expect(desk.locator(".flash-success")).to_contain_text("Caption saved.")

    back_online(ctx, page)
    expect(page.locator("#sync-pill")).to_contain_text("1 need attention", timeout=30_000)
    assert server_caption(page, item_id, photo_id) == "From the website"  # nothing overwritten
    page.goto("/app#/attention")
    card = page.locator(".caption-attention")
    expect(card).to_contain_text("This phone: From the phone")
    expect(card).to_contain_text("Other device: From the website")
    card.locator('input[value="mine"]').check()
    card.locator('button:has-text("Save my choice")').click()
    wait_for_caption(page, item_id, photo_id, "From the phone")
    expect(page.locator("#sync-pill")).to_contain_text("All synced", timeout=30_000)
    assert [e for e in errors if "status of 409" not in e] == []


def test_caption_on_a_photo_waiting_to_upload_goes_with_it(phone, tag, images):
    ctx, page, errors = phone
    item_id = add_piece(page, f"Caption waiting {tag}")
    open_app_and_sync(page)
    go_offline(ctx, page)
    page.goto(f"/app#/piece/s-{item_id}")
    page.set_input_files('input[aria-label="Choose photos"]', str(images["house-red.jpg"]))
    expect(page.locator(".caption-note", has_text="Waiting to upload")).to_be_visible()
    edit_caption(page, f"Back view {tag}")
    expect(page.locator(".photos figcaption")).to_have_text(f"Back view {tag}")
    back_online(ctx, page)
    for _ in range(100):
        photos = {i["id"]: i for i in api_snapshot(page)["items"]}[item_id]["photos"]
        if photos:
            break
        page.wait_for_timeout(200)
    assert [p["caption"] for p in photos] == [f"Back view {tag}"]
    expect(page.locator("#sync-pill")).to_contain_text("All synced", timeout=30_000)
    assert errors == []


def test_a_background_sync_does_not_wipe_a_caption_being_typed(phone, tag, images):
    ctx, page, errors = phone
    item_id = add_piece(page, f"Caption typing {tag}")
    upload_on_website(page, item_id, images["house-red.jpg"])
    open_app_and_sync(page)
    page.goto(f"/app#/piece/s-{item_id}")
    page.locator(".photos .caption-edit-open").first.click()
    page.locator(".caption-form input").fill("Half typed")
    page.locator("h1").click()  # focus leaves the field
    page.click("#sync-pill button")
    expect(page.locator("#sync-pill")).to_contain_text("All synced", timeout=30_000)
    page.wait_for_timeout(300)
    expect(page.locator(".caption-form input")).to_have_value("Half typed")
    assert errors == []
