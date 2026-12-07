"""Printable insurance inventory: every matching piece with its details, values and totals."""

from __future__ import annotations

import datetime as dt
import re

from tests.conftest import add_place, csrf, png_bytes


def add(client, **fields):
    data = {"category": "building", "csrf_token": csrf(client), **fields}
    resp = client.post("/items/new", data=data)
    assert resp.status_code == 302, resp.get_data(as_text=True)
    return int(resp.headers["Location"].rsplit("/", 1)[-1])


def rows(body):
    return re.findall(r"<strong>(.*?)</strong>", body)


def test_inventory_needs_login(client):
    resp = client.get("/inventory")
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]


def test_summary_links_to_the_inventory(logged_in):
    assert 'href="/inventory"' in logged_in.get("/summary").get_data(as_text=True)


def test_inventory_lists_every_piece_with_details_and_totals(logged_in, fake_repo):
    garage = add_place(fake_repo, "Garage")
    tub = add_place(fake_repo, "4", parent=garage, kind="Tub")
    bakery = add(logged_in, name="Bakery", item_number="58.12345", series="Heritage", year_introduced="1990",
                 year_retired="1995", condition_grade="good", condition_notes="Chip on chimney",
                 has_original_box="1", storage_place_id=str(tub), purchase_date="2020-03-04",
                 purchased_from="Estate sale", price_paid="40", estimated_value="120.50")
    add(logged_in, category="figure", name="Carolers", estimated_value="30")
    add(logged_in, name="Unvalued Inn")
    logged_in.post(f"/items/{bakery}/photos", data={"photo": [(png_bytes(), "front.png")],
                                                    "csrf_token": csrf(logged_in)},
                   content_type="multipart/form-data")
    (photo,) = fake_repo.list_photos(bakery)

    body = logged_in.get("/inventory").get_data(as_text=True)
    assert rows(body) == ["Bakery", "Carolers", "Unvalued Inn"]  # every piece, by name, no paging
    assert f'src="/photos/{photo["id"]}/thumb"' in body
    for text in ("Item 58.12345", "Heritage", "1990–1995", "Chip on chimney", "Original box", "No sleeve",
                 "Garage › Tub 4", "from Estate sale", "Paid $40.00", "$120.50", "Not assigned", "No photo"):
        assert text in body, text
    assert "Mar 4, 2020" in body
    assert f"Prepared on {dt.date.today():%b} {dt.date.today().day}, {dt.date.today().year}" in body
    assert re.search(r"<dt>Pieces</dt><dd>3 <span class=\"muted\">\(2 with an estimated value\)", body)
    assert re.search(r"Total estimated value</dt><dd>\s*\$150\.50", body)
    assert re.search(r"Total paid</dt><dd>\s*\$40\.00", body)
    assert "data-print hidden" in body  # the Print button appears only with JavaScript


def test_inventory_filters(logged_in, fake_repo):
    shelf = add_place(fake_repo, "Shelf")
    add(logged_in, name="Bakery", estimated_value="10", storage_place_id=str(shelf))
    add(logged_in, category="figure", name="Carolers")
    add(logged_in, name="Church", village="holy-land", estimated_value="5")

    assert rows(logged_in.get("/inventory?category=figure").get_data(as_text=True)) == ["Carolers"]
    assert rows(logged_in.get("/inventory?valued=1").get_data(as_text=True)) == ["Bakery"]
    assert rows(logged_in.get(f"/inventory?place={shelf}").get_data(as_text=True)) == ["Bakery"]
    assert rows(logged_in.get("/inventory?village=holy-land").get_data(as_text=True)) == ["Church"]
    every = logged_in.get("/inventory?village=all").get_data(as_text=True)
    assert rows(every) == ["Bakery", "Carolers", "Church"]
    assert "All villages" in every and "Holy Land Village" in every
    assert re.search(r"Total estimated value</dt><dd>\s*\$15\.00", every)


def test_inventory_ignores_bad_filter_values(logged_in):
    add(logged_in, name="Bakery")
    for query in ("category=nonsense", "place=abc", "place=-3", "village=atlantis", "valued=yes"):
        resp = logged_in.get(f"/inventory?{query}")
        assert resp.status_code == 200, query
        assert rows(resp.get_data(as_text=True)) == ["Bakery"], query


def test_inventory_shows_amounts_in_other_currencies_separately(logged_in, fake_repo):
    add(logged_in, name="Bakery", estimated_value="100")
    add(logged_in, name="Inn", estimated_value="50", currency="CAD")
    body = logged_in.get("/inventory").get_data(as_text=True)
    assert re.search(r"Total estimated value</dt><dd>\s*\$100\.00 \+ \$50\.00 CAD", body)


def test_inventory_escapes_what_was_typed(logged_in):
    add(logged_in, name="<script>alert(1)</script>", condition_notes="<b>bold</b>", purchased_from="A & B")
    body = logged_in.get("/inventory").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in body and "&lt;script&gt;" in body
    assert "<b>bold</b>" not in body and "A &amp; B" in body


def test_a_place_from_another_village_is_dropped(logged_in, fake_repo):
    garage = add_place(fake_repo, "Garage")
    temple = add_place(fake_repo, "Temple shelf", village="holy-land")
    add(logged_in, name="Bakery", storage_place_id=str(garage))
    add(logged_in, name="Church", village="holy-land")
    # the village was switched while the old village's place was still selected
    body = logged_in.get(f"/inventory?village=holy-land&place={garage}").get_data(as_text=True)
    assert rows(body) == ["Church"] and "stored in" not in body
    assert rows(logged_in.get("/inventory?place=999").get_data(as_text=True)) == ["Bakery"]
    # a place from either village still counts when showing all villages
    every = logged_in.get(f"/inventory?village=all&place={temple}").get_data(as_text=True)
    assert rows(every) == [] and "stored in Temple shelf" in every
    assert rows(logged_in.get(f"/inventory?village=all&place={garage}").get_data(as_text=True)) == ["Bakery"]


def test_retirement_year_shows_without_an_introduction_year(logged_in):
    add(logged_in, name="Bakery", year_retired="1999")
    assert "?–1999" in logged_in.get("/inventory").get_data(as_text=True)
