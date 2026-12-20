"""The Catalog page's filters: entries without photos, entries linked to pieces you own."""

from __future__ import annotations

import pytest

from tests.conftest import csrf


@pytest.fixture
def catalog(logged_in, fake_repo):
    ids = {
        "pictured": fake_repo.add_catalog(item_number="56.65001", name="Pictured Cottage"),
        "bare": fake_repo.add_catalog(item_number="56.65002", name="Bare Cottage"),
        "owned_bare": fake_repo.add_catalog(item_number="56.65003", name="Owned Bare Mill"),
        "owned_pictured": fake_repo.add_catalog(item_number="56.65004", name="Owned Pictured Mill"),
        "unlisted_owned": fake_repo.add_catalog(item_number="56.65009", name="Withdrawn Owned Inn", listed=0),
        "unlisted": fake_repo.add_catalog(item_number="56.65010", name="Withdrawn Inn", listed=0),
    }
    for key in ("pictured", "owned_pictured"):
        fake_repo.add_catalog_photo(ids[key], f"{ids[key]:032x}.jpg", None)
    for key in ("owned_bare", "owned_pictured", "unlisted_owned", "owned_bare"):
        logged_in.post("/items/new", data={"category": "building", "name": f"Mine {key}",
                                           "catalog_id": str(ids[key]), "csrf_token": csrf(logged_in)})
    return ids


def names(body, fake_repo):
    return [r["name"] for r in fake_repo.catalog.values() if f">{r['name']}</a>" in body]


def test_no_photos_yet_lists_entries_without_photos(logged_in, fake_repo, catalog):
    body = logged_in.get("/catalog?missing=1").get_data(as_text=True)
    assert sorted(names(body, fake_repo)) == ["Bare Cottage", "Owned Bare Mill", "Withdrawn Owned Inn"]
    assert "3 entries without photos." in body
    assert f'href="/catalog/{catalog["bare"]}#photos"' in body  # the + placeholder goes straight to uploading


def test_only_pieces_i_own_with_and_without_the_photo_filter(logged_in, fake_repo, catalog):
    body = logged_in.get("/catalog?owned=1").get_data(as_text=True)
    assert sorted(names(body, fake_repo)) == ["Owned Bare Mill", "Owned Pictured Mill", "Withdrawn Owned Inn"]
    assert "You own 2" in body  # two of my pieces are linked to Owned Bare Mill
    body = logged_in.get("/catalog?owned=1&missing=1").get_data(as_text=True)
    assert sorted(names(body, fake_repo)) == ["Owned Bare Mill", "Withdrawn Owned Inn"]
    assert "without photos that linked to pieces you own" in body


def test_filters_combine_with_a_search(logged_in, fake_repo, catalog):
    body = logged_in.get("/catalog?q=Mill&missing=1").get_data(as_text=True)
    assert names(body, fake_repo) == ["Owned Bare Mill"]
    assert "matching “Mill”" in body


def test_plain_search_is_unchanged(logged_in, fake_repo, catalog):
    body = logged_in.get("/catalog?q=Cottage").get_data(as_text=True)
    assert sorted(names(body, fake_repo)) == ["Bare Cottage", "Pictured Cottage"]
    assert "Withdrawn" not in logged_in.get("/catalog?q=Inn").get_data(as_text=True)
    assert "Type at least two characters." in logged_in.get("/catalog?q=C").get_data(as_text=True)


def test_everything_has_photos_message(logged_in, fake_repo):
    entry = fake_repo.add_catalog(item_number="56.1", name="Only One")
    fake_repo.add_catalog_photo(entry, "e" * 32 + ".jpg", None)
    body = logged_in.get("/catalog?missing=1").get_data(as_text=True)
    assert "Every catalog entry has at least one reference photo." in body


def test_pages_of_100(logged_in, fake_repo):
    for n in range(230):
        fake_repo.add_catalog(item_number=f"56.{n:05d}", name=f"Entry {n:03d}")
    first = logged_in.get("/catalog?missing=1").get_data(as_text=True)
    assert "230 entries without photos." in first and "Page 1 of 3." in first
    assert ">Entry 000</a>" in first and ">Entry 100</a>" not in first
    assert 'href="/catalog?missing=1&amp;page=2"' in first
    third = logged_in.get("/catalog?missing=1&page=3").get_data(as_text=True)
    assert ">Entry 229</a>" in third and ">Entry 129</a>" not in third
    assert 'href="/catalog?missing=1&amp;page=2">← Previous' in third


# -- catalog progress: the FakeRepository follows the same rules as the SQL ----------------------


def progress_catalog(fake_repo):
    """Dickens' Village lighted: a retired set of two pieces, two retired and one current piece;
    one Dickens accessory, one Holy Land lighted piece and one general accessory."""
    add = fake_repo.add_catalog
    ids = {
        "set": add(name="Carol Set", village="dickens", source_key="set"),
        "old": add(name="Old Mill", village="dickens"),
        "older": add(name="Older Mill", village="dickens"),
        "new": add(name="New Inn", village="dickens", is_current=1),
        "acc": add(name="Lamp", village="dickens", list_name="accessories"),
        "holy": add(name="Little Town", village="holy-land", list_name="holy-land-lighted"),
        "general": add(name="Fence", list_name="general-accessories"),
    }
    ids["part1"] = add(name="Carol Part One", village="dickens", parent_key="set", parent_name="Carol Set")
    ids["part2"] = add(name="Carol Part Two", village="dickens", parent_key="set", parent_name="Carol Set")
    return ids


def own(fake_repo, catalog_id, village="dickens", category="building"):
    return fake_repo.create_item({"name": "Mine", "category": category, "village": village, "catalog_id": catalog_id})


def test_progress_rules_in_the_fake(fake_repo):
    ids = progress_catalog(fake_repo)
    empty = {"total": 4, "owned": 0, "retired_total": 3, "retired_owned": 0,
             "current_total": 1, "current_owned": 0, "unlinked_buildings": 0}
    assert fake_repo.catalog_progress("dickens") == empty
    for key in ("set", "part1", "part1", "acc"):
        own(fake_repo, ids[key])
    own(fake_repo, ids["new"], village="holy-land")  # another village's piece
    own(fake_repo, None)
    own(fake_repo, None, category="figure")
    assert fake_repo.catalog_progress("dickens") == {**empty, "owned": 1, "retired_owned": 1, "unlinked_buildings": 1}
    assert fake_repo.catalog_progress("holy-land")["total"] == 1
    assert fake_repo.catalog_progress("holy-land")["owned"] == 0

    rows, total = fake_repo.browse_catalog(not_owned=True, village="dickens")
    assert total == 3 and sorted(r["name"] for r in rows) == ["New Inn", "Old Mill", "Older Mill"]
    by_name = {r["name"]: r for r in fake_repo.browse_catalog("Carol", village="dickens")[0]}
    assert (by_name["Carol Set"]["part_count"], by_name["Carol Set"]["parts_owned"]) == (2, 1)
    assert (by_name["Carol Part One"]["part_count"], by_name["Carol Part One"]["parts_owned"]) == (0, 0)

    own(fake_repo, ids["old"])
    fake_repo.catalog[ids["old"]]["listed"] = 0  # taken off the lists after you linked a piece
    after = fake_repo.catalog_progress("dickens")
    assert (after["total"], after["owned"]) == (3, 1)


def progress_block(client):
    body = client.get("/summary").get_data(as_text=True)
    if 'id="catalog-progress"' not in body:
        return None
    start = body.index('id="catalog-progress"')
    return body[start:body.index("</section>", start)]


def test_summary_shows_lighted_progress_for_the_village(logged_in, fake_repo):
    ids = progress_catalog(fake_repo)
    own(fake_repo, ids["part1"])
    own(fake_repo, ids["old"])
    block = progress_block(logged_in)
    assert "Catalog progress" in block and "2 of 4 lighted pieces (50%)" in block
    assert "<dt>Retired</dt><dd>2 of 3</dd>" in block and "<dt>Current</dt><dd>0 of 1</dd>" in block
    assert "See the 2 you don't own" in block and 'href="/catalog?owned=no"' in block
    assert '<progress class="progress-bar" max="4" value="2" aria-label="Lighted pieces owned">' in block
    assert "linked to the catalog" not in block


def test_summary_progress_hidden_without_a_lighted_list(logged_in, fake_repo):
    own(fake_repo, None)
    assert progress_block(logged_in) is None
    fake_repo.add_catalog(name="Fence", list_name="general-accessories")
    fake_repo.add_catalog(name="Lamp", village="dickens", list_name="accessories")
    assert progress_block(logged_in) is None


def test_summary_progress_with_nothing_owned_and_unlinked_buildings(logged_in, fake_repo):
    progress_catalog(fake_repo)
    own(fake_repo, None)
    block = progress_block(logged_in)
    assert "0 of 4 lighted pieces (0%)" in block and 'value="0"' in block and "See the 4 you don't own" in block
    assert "1 of your buildings isn't linked to the catalog, so it isn't counted." in block
    own(fake_repo, None)
    own(fake_repo, None, category="figure")
    own(fake_repo, None, village="holy-land")
    assert "2 of your buildings aren't linked to the catalog, so they aren't counted." in progress_block(logged_in)


def test_summary_progress_rounds_down_and_hides_empty_rows(logged_in, fake_repo):
    ids = progress_catalog(fake_repo)
    fake_repo.catalog[ids["new"]]["listed"] = 0  # the only current piece, taken off the list
    own(fake_repo, ids["set"])
    own(fake_repo, ids["old"])
    block = progress_block(logged_in)
    assert "2 of 3 lighted pieces (66%)" in block and "Current" not in block and "See the 1 you don't own" in block
    own(fake_repo, ids["older"])
    block = progress_block(logged_in)
    assert "3 of 3 lighted pieces (100%)" in block and "you don't own" not in block


def test_summary_progress_counts_the_current_village(logged_in, fake_repo):
    ids = progress_catalog(fake_repo)
    own(fake_repo, ids["old"])
    own(fake_repo, ids["holy"], village="holy-land")
    logged_in.post("/village", data={"village": "holy-land", "csrf_token": csrf(logged_in)})
    block = progress_block(logged_in)
    assert "1 of 1 lighted pieces (100%)" in block and "<dt>Retired</dt><dd>1 of 1</dd>" in block


# -- the Catalog page's "Lighted pieces I don't own" choice and set rows ---------------------------


def test_catalog_lists_lighted_pieces_you_dont_own(logged_in, fake_repo):
    ids = progress_catalog(fake_repo)
    own(fake_repo, ids["old"])
    own(fake_repo, ids["part1"])  # owning one piece of the set owns the set
    body = logged_in.get("/catalog?owned=no").get_data(as_text=True)
    assert sorted(names(body, fake_repo)) == ["New Inn", "Older Mill"]  # no accessories, other villages or parts
    assert '<option value="no" selected>' in body and "2 lighted pieces you don't own." in body
    body = logged_in.get("/catalog?owned=no&q=Inn").get_data(as_text=True)
    assert names(body, fake_repo) == ["New Inn"] and "1 lighted piece you don't own matching “Inn”." in body


def test_catalog_dont_own_empty_states(logged_in, fake_repo):
    ids = progress_catalog(fake_repo)
    for key in ("set", "old", "older", "new"):
        own(fake_repo, ids[key])
    assert "You own every lighted piece." in logged_in.get("/catalog?owned=no").get_data(as_text=True)
    body = logged_in.get("/catalog?owned=no&q=Lamp").get_data(as_text=True)
    assert "No catalog entries match “Lamp” with those filters." in body and "every lighted piece" not in body


def test_catalog_owned_choice_keeps_old_links_and_ignores_bad_values(logged_in, fake_repo, catalog):
    body = logged_in.get("/catalog?owned=1").get_data(as_text=True)
    assert '<option value="1" selected>' in body and "Owned Bare Mill" in names(body, fake_repo)
    body = logged_in.get("/catalog?owned=bogus").get_data(as_text=True)
    assert names(body, fake_repo) == [] and '<option value="" selected>' in body
    assert "Lighted pieces I don't own" in body  # the hint below the form


def test_catalog_dont_own_combines_with_photos_search_and_paging(logged_in, fake_repo):
    ids = progress_catalog(fake_repo)
    fake_repo.add_catalog_photo(ids["old"], "f" * 32 + ".jpg", None)
    body = logged_in.get("/catalog?owned=no&missing=1&q=Old").get_data(as_text=True)
    assert names(body, fake_repo) == ["Older Mill"]
    assert "1 lighted piece you don't own without photos matching “Old”." in body
    for n in range(100):
        fake_repo.add_catalog(item_number=f"56.{n:05d}", name=f"Entry {n:03d}", village="dickens")
    first = logged_in.get("/catalog?owned=no").get_data(as_text=True)
    assert "104 lighted pieces you don't own." in first and 'href="/catalog?owned=no&amp;page=2">Next' in first


def test_set_rows_show_how_many_pieces_you_own(logged_in, fake_repo):
    ids = progress_catalog(fake_repo)
    assert "pieces</span>" not in logged_in.get("/catalog?q=Carol").get_data(as_text=True)
    own(fake_repo, ids["part1"])
    own(fake_repo, ids["part1"])
    body = logged_in.get("/catalog?q=Carol").get_data(as_text=True)
    assert body.count('<span class="badge">You own 1 of 2 pieces</span>') == 1


def test_dont_own_search_finds_a_set_by_its_pieces_name(logged_in, fake_repo):
    ids = progress_catalog(fake_repo)
    body = logged_in.get("/catalog?owned=no&q=Part+One").get_data(as_text=True)
    assert names(body, fake_repo) == ["Carol Set"]  # you don't own Carol Part One: its set is missing
    own(fake_repo, ids["part2"])
    body = logged_in.get("/catalog?owned=no&q=Part+One").get_data(as_text=True)
    assert names(body, fake_repo) == [] and "No catalog entries match “Part One” with those filters." in body


def test_a_page_past_the_end_goes_to_the_last_page(logged_in, fake_repo):
    ids = [fake_repo.add_catalog(item_number=f"56.{n:05d}", name=f"Entry {n:03d}", village="dickens")
           for n in range(101)]
    assert ">Entry 100</a>" in logged_in.get("/catalog?owned=no&page=2").get_data(as_text=True)
    own(fake_repo, ids[100])  # the only piece on page 2
    resp = logged_in.get("/catalog?owned=no&page=2")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/catalog?owned=no&page=1")
    body = logged_in.get("/catalog?owned=no&page=2", follow_redirects=True).get_data(as_text=True)
    assert "100 lighted pieces you don't own." in body and "You own every lighted piece" not in body
    resp = logged_in.get("/catalog?missing=1&q=Entry&page=5")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/catalog?q=Entry&missing=1&page=2")
    assert logged_in.get("/catalog?missing=1&page=2").status_code == 200  # a real page stays put


def test_set_piece_counts_follow_the_lists(logged_in, fake_repo):
    ids = progress_catalog(fake_repo)
    own(fake_repo, ids["part1"])
    fake_repo.catalog[ids["part2"]]["listed"] = 0  # a correction took it off the lists: no longer a piece of the set
    own(fake_repo, ids["part2"], village="holy-land")  # another village's link doesn't keep it
    body = logged_in.get("/catalog?q=Carol+Set").get_data(as_text=True)
    assert '<span class="badge">You own 1 of 1 piece</span>' in body
    fake_repo.catalog[ids["part1"]]["listed"] = 0  # off the lists, but you own it: still counted
    row = next(r for r in fake_repo.browse_catalog("Carol Set", village="dickens")[0] if r["name"] == "Carol Set")
    assert (row["part_count"], row["parts_owned"]) == (1, 1)


def test_dont_own_with_no_photos_yet_says_when_you_own_everything(logged_in, fake_repo):
    ids = progress_catalog(fake_repo)
    for key in ("set", "older", "new"):
        own(fake_repo, ids[key])
    fake_repo.add_catalog_photo(ids["old"], "a" * 32 + ".jpg", None)  # the one you don't own has a photo
    body = logged_in.get("/catalog?owned=no&missing=1").get_data(as_text=True)
    assert "Every lighted piece you don't own has at least one reference photo." in body
    assert "You own every lighted piece." not in body
    own(fake_repo, ids["old"])
    body = logged_in.get("/catalog?owned=no&missing=1").get_data(as_text=True)
    assert "You own every lighted piece." in body and "has at least one reference photo" not in body
