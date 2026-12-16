"""Reference catalog: item-number lookup, duplicates, catalog pages and photos."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from .conftest import add_piece


def pick(page, query, name):
    page.fill("#catalog-lookup", query)
    option = page.locator("#catalog-results [role=option]", has_text=name).first
    expect(option).to_be_visible()
    option.click()


def test_lookup_by_number_variants_fills_form(desk, tag):
    ctx, page, errors = desk
    page.goto("/items/new")
    for query in ("56.65005", "65005", "5665005"):
        page.fill("#catalog-lookup", query)
        expect(page.locator("#catalog-results [role=option]", has_text="Fezziwig's Warehouse")).to_be_visible()
    page.locator("#catalog-results [role=option]", has_text="Fezziwig's Warehouse").click()
    expect(page.locator("#name")).to_have_value("Fezziwig's Warehouse")
    expect(page.locator("#item_number")).to_have_value("56.65005")
    expect(page.locator("#year_introduced")).to_have_value("1986")
    expect(page.locator("#year_retired")).to_have_value("1995")
    expect(page.locator("#category")).to_have_value("building")
    expect(page.locator("#catalog-linked-text")).to_contain_text("part of “Christmas Carol Cottage”")
    page.fill("#name", f"Fezziwig's Warehouse {tag}")
    page.click('button:has-text("Add piece")')
    expect(page.locator(".details")).to_contain_text("Catalog listing")
    expect(page.locator(".details")).to_contain_text("$25.00 US")
    assert errors == []


def test_duplicate_numbers_show_each_name(desk):
    ctx, page, _ = desk
    page.goto("/items/new")
    page.fill("#catalog-lookup", "58576")
    options = page.locator("#catalog-results [role=option]")
    expect(options).to_have_count(2)
    texts = options.all_inner_texts()
    assert any("Christmas Morning Parade" in t for t in texts) and any("London Gas Worker" in t for t in texts)


def test_keyboard_pick_and_enter_never_submits(desk):
    ctx, page, _ = desk
    page.goto("/items/new")
    page.fill("#catalog-lookup", "prize turkey")
    expect(page.locator("#catalog-results [role=option]").first).to_be_visible()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(r"/items/new$"))
    expect(page.locator("#name")).to_have_value("The Big Prize Turkey")
    expect(page.locator("#series")).to_have_value("A Christmas Carol")
    expect(page.locator("#category")).to_have_value("accessory")


def test_unlink_catalog_on_edit(desk, tag):
    ctx, page, _ = desk
    page.goto("/items/new")
    pick(page, "6015650", "Lord Lilliput")
    page.fill("#name", f"Lilliput {tag}")
    page.click('button:has-text("Add piece")')
    page.click('a.button:has-text("Edit")')
    expect(page.locator("#catalog-linked")).to_contain_text("Lord Lilliput")
    page.check("#catalog_unlink")
    page.click('button:has-text("Save changes")')
    expect(page.locator(".details")).not_to_contain_text("Catalog listing")


def test_catalog_pages_photos_and_add_to_collection(desk, tag, images):
    ctx, page, errors = desk
    page.click("nav >> text=Catalog")
    page.fill("#q", "56.65080")
    page.click('button:has-text("Search")')
    page.click("text=Blythe Pond Mill House")
    expect(page.locator("h1")).to_contain_text("Blythe Pond Mill House")
    expect(page.locator(".details")).to_contain_text("$37.00 US")
    page.set_input_files("#photo", [str(images["house-red.jpg"])])
    page.click('#photos button:has-text("Upload")')
    expect(page.locator(".flash-success")).to_contain_text("Added 1 photo.")
    catalog_url = page.url.split("#")[0]

    page.click("text=Add to my collection")
    expect(page.locator("#name")).to_have_value("Blythe Pond Mill House")
    page.fill("#name", f"Blythe Pond {tag}")
    page.click('button:has-text("Add piece")')
    expect(page.locator("#photos")).to_contain_text("Catalog reference photos")
    expect(page.locator('#photos img[src*="/catalog-photos/"]').first).to_be_visible()

    page.goto(catalog_url)
    expect(page.locator("section", has_text="In your collection")).to_contain_text(f"Blythe Pond {tag}")
    page.goto("/items/new")
    page.fill("#catalog-lookup", "56.65080")
    expect(page.locator("#catalog-results img.combo-thumb").first).to_be_visible()
    assert errors == []


def _entry(page, number, name):
    results = page.request.get(f"/catalog/search?q={number}").json()["results"]
    return next(r for r in results if r["name"] == name)


def test_pieces_you_already_own_are_noted_never_blocked(desk, tag):
    ctx, page, errors = desk
    entry = _entry(page, "56.57533", "Sir John Falstaff Inn")
    owned = entry["owned_count"]  # the test database is shared, so count from what is there
    note = page.locator("#catalog-owned")

    page.goto(entry["url"])
    page.click("text=Add to my collection")
    if owned:
        expect(note).to_contain_text(f"You already own {owned} of these")
    else:
        expect(note).to_be_hidden()
    page.fill("#name", f"Falstaff {tag}")
    page.click('button:has-text("Add piece")')
    page.wait_for_url(re.compile(r"/items/\d+$"))
    owned += 1

    page.goto("/catalog?q=56.57533")
    expect(page.locator("tr", has_text="Sir John Falstaff Inn").locator(".badge")).to_have_text(f"You own {owned}")

    # Opened from the catalog again: a note, which goes away if the link is removed.
    page.goto(entry["url"])
    page.click("text=Add to my collection")
    expect(note).to_have_text(f"You already own {owned} of these. You can still add another.")
    page.check("#catalog_unlink")
    expect(note).to_be_hidden()
    page.uncheck("#catalog_unlink")
    expect(note).to_be_visible()
    # The count is for this village's pieces, so it goes away if the piece is put in another village.
    page.select_option("#village", "holy-land")
    expect(note).to_be_hidden()

    # Picked with the lookup on a blank Add form; saving another copy still works.
    page.goto("/items/new")
    expect(note).to_be_hidden()
    page.fill("#catalog-lookup", "56.57533")
    option = page.locator("#catalog-results [role=option]", has_text="Sir John Falstaff Inn").first
    expect(option.locator(".combo-owned")).to_contain_text(f"You own {owned}")
    option.click()
    expect(note).to_have_text(f"You already own {owned} of these. You can still add another.")
    page.fill("#name", f"Falstaff again {tag}")
    page.click('button:has-text("Add piece")')
    page.wait_for_url(re.compile(r"/items/\d+$"))
    assert _entry(page, "56.57533", "Sir John Falstaff Inn")["owned_count"] == owned + 1


def remove_reference_photos(page, number):
    """Other tests add photos to this entry, so a reused e2e database starts with some."""
    page.goto(f"/catalog?q={number}")
    page.locator("tbody tr", has_text=number).locator("td.primary a").first.click()
    remove = page.locator("#photos form[action$='/delete']")
    while remove.count():
        with page.expect_navigation():
            remove.first.evaluate("form => form.requestSubmit()")
    expect(page.locator("#photos img")).to_have_count(0)


def test_find_owned_entries_that_need_photos(desk, tag, images):
    ctx, page, errors = desk
    remove_reference_photos(page, "56.65161")
    page.goto("/items/new")
    page.fill('#catalog-lookup', "56.65161")
    page.locator("#catalog-results li").first.click()
    page.fill("#name", f"Needs photo {tag}")
    page.click('button:has-text("Add piece")')
    page.wait_for_url(re.compile(r"/items/\d+$"))

    page.goto("/catalog")
    page.check('input[name="missing"]')
    page.select_option("#owned", "1")
    page.click('form.card button[type="submit"]')
    expect(page).to_have_url(re.compile(r"(?=.*[?&]missing=1)(?=.*[?&]owned=1)"))
    row = page.locator("tbody tr", has_text="56.65161")
    expect(row).to_contain_text("You own")
    row.locator("a.thumb-missing").click()
    expect(page).to_have_url(re.compile(r"/catalog/\d+#photos$"))
    page.set_input_files("#photo", str(images["house-red.jpg"]))
    page.click('#photos button:has-text("Upload")')
    expect(page.locator(".flash-success")).to_contain_text("Added 1 photo.")

    page.goto("/catalog?missing=1&owned=1")
    expect(page.locator("tbody tr", has_text="56.65161")).to_have_count(0)
    assert errors == []


def test_use_a_piece_photo_as_catalog_photo(desk, tag, tmp_path):
    from PIL import Image

    ctx, page, errors = desk
    # A photo no other test uploads: the entry may already hold the shared sample images,
    # and the copy is refused (correctly) when the entry already has the same photo.
    unique = tmp_path / "unique.jpg"
    Image.new("RGB", (640, 480), tuple(int(tag[-6:][i:i + 2], 16) for i in (0, 2, 4))).save(unique)
    page.goto("/items/new")
    page.fill("#catalog-lookup", "56.65161")
    page.locator("#catalog-results li").first.click()
    page.fill("#name", f"Copied photo {tag}")
    page.click('button:has-text("Add piece")')
    page.wait_for_url(re.compile(r"/items/\d+$"))
    page.set_input_files("#photo", str(unique))
    page.click('#photos button:has-text("Upload")')
    expect(page.locator(".flash-success")).to_contain_text("Added 1 photo.")
    figure = page.locator("#photos [data-gallery] .photo").first
    figure.locator("summary").click()
    figure.locator("input[name=caption]").fill(f"Front {tag}")
    figure.locator('button:has-text("Save caption")').click()
    page.locator("#photos [data-gallery] .photo").first.locator("summary").click()
    page.locator('button:has-text("Use as catalog photo")').click()
    expect(page.locator(".flash-success")).to_contain_text("Added to the catalog entry's reference photos.")
    # the piece page now shows it among the catalog reference photos too (the second gallery)
    expect(page.locator("#photos [data-gallery]").nth(1)).to_contain_text(f"Front {tag}")
    page.locator('a:has-text("Manage catalog photos")').click()
    expect(page.locator("#photos figcaption", has_text=f"Front {tag}")).to_be_visible()
    assert errors == []


def test_lighted_pieces_you_dont_own(desk, tag):
    ctx, page, errors = desk
    set_row = page.locator("tbody tr").filter(has=page.get_by_role("link", name="Barely Bree", exact=True))
    page.goto("/catalog?q=56.59005")
    already_owned = "You own" in set_row.inner_text()  # the e2e database may be reused
    page.goto("/catalog?owned=no&q=56.59005")
    expect(set_row).to_have_count(0 if already_owned else 1)
    expect(page.locator("tbody tr", has_text="part of")).to_have_count(0)  # a set's pieces are never listed

    page.goto("/items/new")
    pick(page, "56.59005", "Barn")  # one of the set's two pieces
    page.fill("#name", f"Barn {tag}")
    page.click('button:has-text("Add piece")')
    page.wait_for_url(re.compile(r"/items/\d+$"))

    page.goto("/catalog?owned=no&q=56.59005")
    expect(set_row).to_have_count(0)
    page.goto("/catalog?q=56.59005")
    expect(set_row).to_contain_text(re.compile(r"You own \d+ of 2 pieces"))
    assert errors == []
