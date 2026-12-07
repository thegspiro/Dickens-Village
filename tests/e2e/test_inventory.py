"""Printable insurance inventory: the Print button and the printed layout in a real browser."""

from __future__ import annotations

from playwright.sync_api import expect

from .conftest import add_piece


def test_inventory_prints_cleanly(desk, tag, images):
    ctx, page, errors = desk
    item_id = add_piece(page, f"Insured {tag}", item_number=f"58.{tag[-5:]}", estimated_value="250",
                        condition_grade="excellent", has_original_box="1")
    page.goto(f"/items/{item_id}")
    page.set_input_files("#photo", [str(images["house-red.jpg"])])
    page.click('#photos button:has-text("Upload")')
    expect(page.locator(".flash-success")).to_contain_text("Added 1 photo")

    page.goto("/summary")
    page.click('a:has-text("Open a printable inventory")')
    page.select_option("#category", "building")
    page.check("input[name=valued]")
    page.click('button:has-text("Show")')
    row = page.locator("table.inventory tbody tr", has_text=f"Insured {tag}")
    expect(row).to_contain_text("$250.00")
    expect(row).to_contain_text("Original box")
    photo = row.locator(".inventory-photo img")
    expect(photo).to_be_visible()
    page.wait_for_function("img => img.complete && img.naturalWidth > 0", arg=photo.element_handle())

    page.evaluate("() => { window.print = () => { window.__printed = (window.__printed || 0) + 1; }; }")
    page.click('button:has-text("Print or save as PDF")')
    assert page.evaluate("window.__printed") == 1

    page.emulate_media(media="print")
    expect(page.locator(".site-header")).to_be_hidden()
    expect(page.locator("form.filters")).to_be_hidden()
    expect(page.locator("h1")).to_have_text("Insurance inventory")
    expect(row).to_be_visible()
    assert page.locator("table.inventory thead").evaluate("el => getComputedStyle(el).display") == "table-header-group"
    assert row.evaluate("el => getComputedStyle(el).breakInside") == "avoid"
    assert page.pdf(format="Letter")[:4] == b"%PDF"
    assert errors == []  # includes Content-Security-Policy violations


def test_long_seller_name_never_pushes_values_off_the_page(desk, tag):
    ctx, page, errors = desk
    seller = "Estate auction " + "x" * 120 + " and " + "Long name " * 6
    add_piece(page, f"Long seller {tag}", estimated_value="777", purchased_from=seller[:200])
    page.goto("/inventory")
    page.emulate_media(media="print")
    page.set_viewport_size({"width": 816, "height": 1056})  # US Letter at 96 dpi
    value = page.locator("table.inventory tbody tr", has_text=f"Long seller {tag}").locator("td.num")
    expect(value).to_have_text("$777.00")
    assert page.evaluate("document.documentElement.scrollWidth") <= 816
    box = value.bounding_box()
    assert box["x"] + box["width"] <= 816
    assert errors == []
