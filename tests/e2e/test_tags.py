"""Tags in a real browser: add a tag, print its label, open its link, blank tags,
and writing an NFC tag (with a stand-in for Chrome's NDEFReader)."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from .conftest import BASE_URL, add_piece, add_place

FAKE_NFC = """
window.__nfcWrites = [];
window.NDEFReader = class {
  async write(message, options) { window.__nfcWrites.push(message.records[0]); }
};
"""


def test_tag_a_piece_print_its_label_and_open_its_link(desk, tag):
    ctx, page, errors = desk
    shelf = add_place(page, f"Shelf {tag}")
    item_id = add_piece(page, f"Tagged {tag}", item_number="56.58301", storage_place_id=shelf)
    page.click('#tags button:has-text("Add a tag")')
    expect(page.locator(".flash-success")).to_contain_text("Made tag")
    code = page.locator("#tags .tag-code").first.inner_text()
    assert re.fullmatch(r"[2-9A-HJKMNP-Z]{8}", code)
    expect(page.locator("#tags .nfc-write")).to_be_hidden()  # desktop Chrome has no Web NFC

    page.click('#tags a:has-text("Print label")')
    expect(page.locator(".label")).to_have_count(1)
    expect(page.locator(".label svg")).to_have_count(1)
    label = page.locator(".label")
    expect(label).to_contain_text(f"Tagged {tag}")
    expect(label).to_contain_text(f"Shelf {tag}")
    expect(label).to_contain_text(code)
    expect(page.locator("#print-labels")).to_be_visible()
    page.select_option("#size", "1x1")
    expect(page.locator(".label.square")).to_have_count(1)
    page.emulate_media(media="print")
    expect(page.locator(".no-print")).to_be_hidden()
    page.emulate_media(media="screen")

    page.goto(f"/t/{code.lower()}")
    expect(page).to_have_url(re.compile(rf"/items/{item_id}$"))
    assert errors == []


def test_blank_tags_attach_by_code_then_open_the_place(desk, tag):
    ctx, page, errors = desk
    page.goto("/tags")
    page.fill("#count", "2")
    page.click('button:has-text("Make and print")')
    expect(page.locator(".label")).to_have_count(2)
    expect(page.locator(".label").first).to_contain_text("Blank tag")
    code = page.locator(".label .code").first.inner_text()

    page.goto(f"/t/{code}")
    expect(page).to_have_url(re.compile(rf"/tags/{code}$"))
    expect(page.locator(".flash-success")).to_contain_text("This tag is blank")

    drawer = add_place(page, f"Drawer {tag}")
    page.fill("#tags input[name=code]", f"{code[:4].lower()}-{code[4:].lower()}")
    page.click('#tags button:has-text("Attach")')
    expect(page.locator(".flash-success")).to_contain_text(f"Tag {code} attached.")
    expect(page.locator("#tags .tag-code")).to_have_text(code)
    page.goto(f"/t/{code}")
    expect(page).to_have_url(re.compile(rf"/places/{drawer}$"))
    assert errors == []


def test_write_nfc_tag_and_copy_link(make_context, tag):
    from .conftest import login

    ctx, page, errors = make_context()
    ctx.add_init_script(FAKE_NFC)
    ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE_URL)
    login(page)
    item_id = add_piece(page, f"NFC {tag}")
    page.click('#tags button:has-text("Add a tag")')
    code = page.locator("#tags .tag-code").first.inner_text()
    write = page.locator("#tags .nfc-write")
    expect(write).to_be_visible()
    write.click()
    expect(page.locator("#tags .nfc-status")).to_contain_text("Written.")
    assert page.evaluate("window.__nfcWrites") == [{"recordType": "url", "data": f"{BASE_URL}/t/{code}"}]
    page.click("#tags .nfc-copy")
    expect(page.locator("#tags .nfc-status")).to_contain_text("Link copied.")
    assert page.evaluate("navigator.clipboard.readText()") == f"{BASE_URL}/t/{code}"
    assert page.url.endswith(f"/items/{item_id}#tags")
    assert errors == []


def test_printed_code_is_never_cut_off(desk, tag):
    """The code under the QR code is typed in to attach a label, so it must show in full at every size."""
    ctx, page, errors = desk
    page.goto("/tags")
    page.fill("#count", "1")
    page.click('button:has-text("Make and print")')
    codes = page.url.split("codes=", 1)[1]
    page.emulate_media(media="print")
    for size in ("2.25x1.25", "2x1", "1.5x1", "1x1", "4x2", "4x6"):
        page.goto(f"/labels?codes={codes}&size={size}")
        fits = page.evaluate("""() => {
          const code = document.querySelector('.label .code'), label = document.querySelector('.label');
          const c = code.getBoundingClientRect(), l = label.getBoundingClientRect();
          return code.scrollWidth <= code.clientWidth + 0.5 && c.right <= l.right + 0.5 && c.bottom <= l.bottom + 0.5;
        }""")
        assert fits, size
    assert errors == []
