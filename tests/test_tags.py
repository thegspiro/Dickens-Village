"""Tags: the pure rules (app/tags.py), the /t/<code> link, tag pages and label printing."""

from decimal import Decimal

import pytest

from app import tags as t
from app.config import ConfigError, load_config
from tests.conftest import add_place, csrf, make_env


# -- pure rules --------------------------------------------------------------------

def test_codes_use_an_alphabet_without_look_alikes():
    codes = {t.new_code() for _ in range(300)}
    assert len(codes) == 300
    for code in codes:
        assert len(code) == 8 and set(code) <= set(t.ALPHABET)
    assert not set("01OIL") & set(t.ALPHABET)


def test_normalize_code():
    assert t.normalize_code(" k7q2-xm9p ") == "K7Q2XM9P"
    assert t.normalize_code("K7Q2 XM9P") == "K7Q2XM9P"
    for bad in (None, "", "K7Q2XM9", "K7Q2XM9PP", "K7Q2XM90", "K7Q2XMIP", "../../etc", "K7Q2XM9P;"):
        assert t.normalize_code(bad) is None, bad


def test_parse_codes():
    assert t.parse_codes("K7Q2XM9P,abcdefgh,K7Q2XM9P") == ["K7Q2XM9P", "ABCDEFGH"]
    assert t.parse_codes("K7Q2XM9P,nope") is None
    assert t.parse_codes("") is None and t.parse_codes(None) is None
    assert t.parse_codes(",".join(["K7Q2XM9P"] * 3), limit=2) is None


def test_parse_note():
    assert t.parse_note("  Foam \n insert ") == ("Foam insert", None)
    assert t.parse_note("") == (None, None)
    assert t.parse_note("x" * 61)[1] is not None


def test_base_url():
    assert t.clean_base_url("https://village.example.com/") == "https://village.example.com"
    assert t.clean_base_url("http://192.168.1.5:8000") == "http://192.168.1.5:8000"
    assert t.clean_base_url("") is None and t.clean_base_url(None) is None
    for bad in ("village.example.com", "ftp://x", "https://", "https://x/?a=1", "https://u:p@x", "javascript:alert(1)",
                "https://village.example.com#", "https://village.example.com?", "https://village.example.com:99999",
                "https://village.example.com:port"):
        with pytest.raises(ValueError):
            t.clean_base_url(bad)
    assert t.tag_url("https://v.example/", "K7Q2XM9P") == "https://v.example/t/K7Q2XM9P"


def test_public_base_url_setting(tmp_path):
    env = make_env(tmp_path)
    assert load_config(env).public_base_url is None
    assert load_config({**env, "PUBLIC_BASE_URL": "https://v.example/"}).public_base_url == "https://v.example"
    with pytest.raises(ConfigError, match="PUBLIC_BASE_URL"):
        load_config({**env, "PUBLIC_BASE_URL": "v.example"})


def test_label_sizes():
    size = t.parse_label_size("2.25x1.25")
    assert (size.width, size.height, size.key, size.layout) == (Decimal("2.25"), Decimal("1.25"), "2.25x1.25", "wide")
    assert t.parse_label_size("4 × 6").layout == "tall"
    assert t.parse_label_size("1x1").layout == "square"
    assert t.parse_label_size("1.5X1").key == "1.5x1"
    assert t.parse_label_size(".75x1.5").key == "0.75x1.5"
    for bad in (None, "", ".", ".x1", ".5x1", "0.5x1", "9x1", "2x", "2.255x1", "-2x1", "2;x1", "1e1x1"):
        assert t.parse_label_size(bad) is None, bad
    assert all(t.parse_label_size(key) for key, _ in t.LABEL_PRESETS)


@pytest.mark.parametrize("raw", [key for key, _ in t.LABEL_PRESETS]
                         + ["0.75x0.75", "1x0.75", "1.25x0.75", "1.5x0.75", "1.75x1", "3x0.75", "8x0.75", "0.75x8"])
def test_the_printed_code_always_fits(raw):
    """The code is typed in to attach a label, so it must never be cut off."""
    size = t.parse_label_size(raw)
    m = t.label_metrics(size)
    w, h = float(size.width), float(size.height)
    assert m.qr >= min(w, h) * 0.5  # still big enough to scan
    if m.layout == "wide":
        assert w - 3 * m.pad - m.qr >= m.code_width
    else:
        assert m.code_width <= w - 2 * m.pad
    if m.layout == "tall":
        assert m.qr <= w - 2 * m.pad


def test_narrow_wide_labels_keep_the_code_whole():
    m = t.label_metrics(t.parse_label_size("1.5x1"))
    assert m.layout == "wide" and m.qr < 0.88  # the QR code gives up some width for the code
    assert t.label_metrics(t.parse_label_size("0.98x0.75")).layout == "square"  # no room left beside it


def test_qr_svg_is_a_plain_svg():
    svg = t.qr_svg("https://v.example/t/K7Q2XM9P")
    assert svg.startswith("<svg") and "viewBox" in svg and "<script" not in svg and 'width="' not in svg


# -- website -----------------------------------------------------------------------

def add_item(client, **fields):
    data = {"category": "building", "name": "Fezziwig's Warehouse", "csrf_token": csrf(client)}
    data.update(fields)
    resp = client.post("/items/new", data=data)
    assert resp.status_code == 302, resp.get_data(as_text=True)
    return int(resp.headers["Location"].rstrip("/").split("/")[-1])


def new_tag(client, kind, target_id):
    resp = client.post("/tags/new", data={"kind": kind, "target_id": str(target_id), "csrf_token": csrf(client)})
    assert resp.status_code == 302
    return resp


def only_code(fake_repo):
    (code,) = fake_repo.tags
    return code


def test_add_a_tag_to_a_piece_and_scan_it(logged_in, fake_repo):
    item_id = add_item(logged_in)
    resp = new_tag(logged_in, "item", item_id)
    assert resp.headers["Location"].endswith(f"/items/{item_id}#tags")
    code = only_code(fake_repo)
    page = logged_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert code in page and f"http://localhost/t/{code}" in page and "Print label" in page
    for typed in (code, code.lower(), f"{code[:4]}-{code[4:]}"):
        resp = logged_in.get(f"/t/{typed}")
        assert resp.status_code == 302 and resp.headers["Location"] == f"/items/{item_id}", typed
    assert logged_in.get("/t/K7Q2XM9P").status_code == 404
    assert logged_in.get("/t/not-a-code").status_code == 404


def test_scanning_needs_login_and_comes_back(client, logged_in, fake_repo):
    item_id = add_item(logged_in)
    new_tag(logged_in, "item", item_id)
    code = only_code(fake_repo)
    logged_in.post("/logout", data={"csrf_token": csrf(logged_in)})
    resp = client.get(f"/t/{code}")
    assert resp.status_code == 302 and f"next=/t/{code}" in resp.headers["Location"]


def test_extra_and_place_tags_open_their_pages(logged_in, fake_repo):
    item_id = add_item(logged_in)
    logged_in.post(f"/items/{item_id}/extras", data={"description": "Light cord", "csrf_token": csrf(logged_in)})
    (extra_id,) = fake_repo.extras
    drawer = add_place(fake_repo, "Drawer 3")
    resp = new_tag(logged_in, "extra", extra_id)
    assert resp.headers["Location"].endswith(f"/items/{item_id}/extras/{extra_id}/edit#tags")
    extra_code = only_code(fake_repo)
    new_tag(logged_in, "place", drawer)
    place_code = next(c for c in fake_repo.tags if c != extra_code)
    assert logged_in.get(f"/t/{extra_code}").headers["Location"] == f"/items/{item_id}#extra-{extra_id}"
    assert logged_in.get(f"/t/{place_code}").headers["Location"] == f"/places/{drawer}"
    assert place_code in logged_in.get(f"/places/{drawer}").get_data(as_text=True)
    assert extra_code in logged_in.get(f"/items/{item_id}/extras/{extra_id}/edit").get_data(as_text=True)
    assert f'id="extra-{extra_id}"' in logged_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert logged_in.post("/tags/new", data={"kind": "place", "target_id": "999",
                                             "csrf_token": csrf(logged_in)}).status_code == 404


def test_blank_tags_are_made_printed_and_attached(logged_in, fake_repo):
    resp = logged_in.post("/tags/new", data={"count": "3", "csrf_token": csrf(logged_in)})
    assert resp.status_code == 302 and "/labels?codes=" in resp.headers["Location"]
    assert len(fake_repo.tags) == 3
    sheet = logged_in.get(resp.headers["Location"]).get_data(as_text=True)
    assert sheet.count("<svg") == 3 and sheet.count("Blank tag") == 3
    for bad in ("0", "101", "lots"):
        logged_in.post("/tags/new", data={"count": bad, "csrf_token": csrf(logged_in)})
    assert len(fake_repo.tags) == 3

    code = next(iter(fake_repo.tags))
    resp = logged_in.get(f"/t/{code}")
    assert resp.headers["Location"] == f"/tags/{code}"
    page = logged_in.get(f"/tags/{code}").get_data(as_text=True)
    assert "This tag is blank" in page and "isn't on anything yet" in page

    # attach it from a place's page by typing the code
    shelf = add_place(fake_repo, "Shelf")
    resp = logged_in.post("/tags/attach", data={"kind": "place", "target_id": str(shelf), "code": code.lower(),
                                                "csrf_token": csrf(logged_in)})
    assert resp.headers["Location"].endswith(f"/places/{shelf}#tags")
    assert fake_repo.tags[code]["place_id"] == shelf
    assert "Tag " + code + " attached." in logged_in.get(resp.headers["Location"]).get_data(as_text=True)
    assert logged_in.get(f"/t/{code}").headers["Location"] == f"/places/{shelf}"
    blank = logged_in.get("/tags?blank=1").get_data(as_text=True)
    assert code not in blank and blank.count('class="tag-code"') == 2


def test_attach_by_code_reports_bad_codes(logged_in, fake_repo):
    item_id = add_item(logged_in)
    for typed, message in (("nope", "8-character code"), ("K7Q2XM9P", "no tag with that code")):
        resp = logged_in.post("/tags/attach", data={"kind": "item", "target_id": str(item_id), "code": typed,
                                                    "csrf_token": csrf(logged_in)}, follow_redirects=True)
        assert message in resp.get_data(as_text=True)
    assert logged_in.post("/tags/attach", data={"kind": "spaceship", "target_id": "1", "code": "K7Q2XM9P",
                                                "csrf_token": csrf(logged_in)}).status_code == 400


def test_move_detach_note_and_delete(logged_in, fake_repo):
    first = add_item(logged_in, name="Bakery")
    second = add_item(logged_in, name="Mill")
    new_tag(logged_in, "item", first)
    code = only_code(fake_repo)
    resp = logged_in.post(f"/tags/{code}/attach", data={"target": f"item:{second}", "csrf_token": csrf(logged_in)},
                          follow_redirects=True)
    assert "It was on “Bakery” before." in resp.get_data(as_text=True)
    assert fake_repo.tags[code]["item_id"] == second
    resp = logged_in.post(f"/tags/{code}/attach", data={"target": "", "csrf_token": csrf(logged_in)},
                          follow_redirects=True)
    assert "Choose a piece, extra or place." in resp.get_data(as_text=True)

    logged_in.post(f"/tags/{code}/note", data={"note": " Foam  insert ", "csrf_token": csrf(logged_in)})
    assert fake_repo.tags[code]["note"] == "Foam insert"
    assert "Foam insert" in logged_in.get(f"/items/{second}").get_data(as_text=True)
    resp = logged_in.post(f"/tags/{code}/note", data={"note": "x" * 61, "csrf_token": csrf(logged_in)},
                          follow_redirects=True)
    assert "60 characters" in resp.get_data(as_text=True) and fake_repo.tags[code]["note"] == "Foam insert"

    logged_in.post(f"/tags/{code}/detach", data={"csrf_token": csrf(logged_in)})
    assert fake_repo.tags[code]["item_id"] is None
    logged_in.post(f"/tags/{code}/delete", data={"csrf_token": csrf(logged_in)})
    assert code not in fake_repo.tags
    assert logged_in.get(f"/t/{code}").status_code == 404
    assert logged_in.post(f"/tags/{code}/delete", data={"csrf_token": csrf(logged_in)}).status_code == 404


def test_tag_page_names_the_village_of_places_and_extras(logged_in, fake_repo):
    dickens = add_place(fake_repo, "Garage")
    holy = add_place(fake_repo, "Garage", village="holy-land")
    logged_in.post("/tags/new", data={"count": "1", "csrf_token": csrf(logged_in)})
    page = logged_in.get(f"/tags/{only_code(fake_repo)}").get_data(as_text=True)
    assert f'<option value="place:{dickens}" >Garage · Dickens\' Village</option>' in page.replace("&#39;", "'")
    assert f'value="place:{holy}" >Garage · Holy Land' in page


def test_tag_list_pages(logged_in, fake_repo, monkeypatch):
    from app import views

    monkeypatch.setattr(views, "TAGS_PER_PAGE", 2)
    logged_in.post("/tags/new", data={"count": "5", "csrf_token": csrf(logged_in)})
    oldest = min(fake_repo.tags.values(), key=lambda row: row["id"])["code"]
    first = logged_in.get("/tags?blank=1").get_data(as_text=True)
    assert "Page 1 of 3" in first and oldest not in first and "/tags?page=2&amp;blank=1" in first
    last = logged_in.get("/tags?blank=1&page=3").get_data(as_text=True)
    assert oldest in last and "Tags <span class=\"muted\">(5)</span>" in last


def test_tag_page_redirects_to_its_canonical_code(logged_in, fake_repo):
    logged_in.post("/tags/new", data={"count": "1", "csrf_token": csrf(logged_in)})
    code = only_code(fake_repo)
    resp = logged_in.get(f"/tags/{code.lower()}")
    assert resp.status_code == 302 and resp.headers["Location"] == f"/tags/{code}"


def test_deleting_a_piece_leaves_its_tags_blank(logged_in, fake_repo):
    item_id = add_item(logged_in)
    new_tag(logged_in, "item", item_id)
    code = only_code(fake_repo)
    logged_in.post(f"/items/{item_id}/delete", data={"csrf_token": csrf(logged_in)})
    assert fake_repo.tags[code]["item_id"] is None
    assert logged_in.get(f"/t/{code}").headers["Location"] == f"/tags/{code}"


def test_writes_need_the_security_token(logged_in, fake_repo):
    item_id = add_item(logged_in)
    assert logged_in.post("/tags/new", data={"kind": "item", "target_id": str(item_id)}).status_code == 400
    assert fake_repo.tags == {}


def test_label_page_contents_and_sizes(logged_in, fake_repo):
    garage = add_place(fake_repo, "Garage")
    drawer = add_place(fake_repo, "3", parent=garage, kind="Drawer")
    item_id = add_item(logged_in, name="Old Curiosity Shop", item_number="56.59056", storage_place_id=str(drawer))
    new_tag(logged_in, "item", item_id)
    new_tag(logged_in, "place", drawer)
    item_code = next(c for c, row in fake_repo.tags.items() if row["item_id"])
    place_code = next(c for c, row in fake_repo.tags.items() if row["place_id"])
    resp = logged_in.get(f"/labels?codes={item_code},{place_code}")
    page = resp.get_data(as_text=True)
    assert resp.status_code == 200 and page.count("<svg") == 2
    assert "Old Curiosity Shop" in page and "#56.59056" in page and "Garage › Drawer 3" in page
    assert item_code in page and place_code in page
    assert 'class="label wide"' in page and "/labels.css?size=2.25x1.25" in page
    assert 'class="label tall"' in logged_in.get(f"/labels?codes={item_code}&size=4x6").get_data(as_text=True)
    custom = logged_in.get(f"/labels?codes={item_code}&size=custom&w=3&h=1.5").get_data(as_text=True)
    assert "/labels.css?size=3x1.5" in custom and "3 × 1.5 in" in custom
    # a bad custom size falls back to the default; w/h are ignored for a preset
    assert "/labels.css?size=2.25x1.25" in logged_in.get(
        f"/labels?codes={item_code}&size=custom&w=40&h=1").get_data(as_text=True)
    assert "/labels.css?size=2x1" in logged_in.get(
        f"/labels?codes={item_code}&size=2x1&w=3&h=3").get_data(as_text=True)
    assert logged_in.get("/labels?codes=bad").status_code == 404
    assert logged_in.get("/labels?codes=K7Q2XM9P").status_code == 404
    assert logged_in.get("/labels").status_code == 404


def test_label_stylesheet(logged_in):
    resp = logged_in.get("/labels.css?size=2.25x1.25")
    css = resp.get_data(as_text=True)
    assert resp.mimetype == "text/css" and "@page { size: 2.25in 1.25in; margin: 0; }" in css
    assert "@page { size: 2.25in 1.25in" in logged_in.get("/labels.css?size=</style>").get_data(as_text=True)


def test_labels_use_public_base_url(tmp_path, fake_repo):
    from app import create_app
    from tests.conftest import ADMIN_PASSWORD, ADMIN_USER, csrf_from

    app = create_app(load_config({**make_env(tmp_path), "PUBLIC_BASE_URL": "https://village.example.com"}),
                     repo_factory=lambda _cfg: fake_repo)
    client = app.test_client()
    client.post("/login", data={"username": ADMIN_USER, "password": ADMIN_PASSWORD,
                                "csrf_token": csrf_from(client.get("/login"))})
    client.post("/tags/new", data={"count": "1", "csrf_token": csrf_from(client.get("/tags"))})
    code = only_code(fake_repo)
    page = client.get(f"/tags/{code}").get_data(as_text=True)
    assert f"https://village.example.com/t/{code}" in page and "PUBLIC_BASE_URL" not in page


def test_names_on_labels_and_tag_pages_are_escaped(logged_in, fake_repo):
    item_id = add_item(logged_in, name="<script>alert(1)</script>")
    new_tag(logged_in, "item", item_id)
    code = only_code(fake_repo)
    logged_in.post(f"/tags/{code}/note", data={"note": "<b>x</b>", "csrf_token": csrf(logged_in)})
    for path in (f"/labels?codes={code}", f"/tags/{code}", "/tags", f"/items/{item_id}"):
        body = logged_in.get(path).get_data(as_text=True)
        assert "<script>alert(1)</script>" not in body and "<b>x</b>" not in body, path


def test_tag_pages_need_login(client):
    for path in ("/tags", "/tags/K7Q2XM9P", "/labels?codes=K7Q2XM9P", "/labels.css", "/t/K7Q2XM9P"):
        assert client.get(path).status_code == 302, path


def test_export_lists_tags(logged_in, fake_repo):
    import datetime as dt

    from app import export

    item_id = add_item(logged_in)
    new_tag(logged_in, "item", item_id)
    code = only_code(fake_repo)
    doc = export.collection_json(fake_repo.export_data(), dt.datetime(2026, 12, 10))
    assert doc["tags"] == [{"code": code, "item_id": item_id, "extra_id": None, "place_id": None, "note": None,
                            "added": "2026-12-01T09:00:00"}]


def test_picker_tells_copies_of_a_piece_apart(logged_in, fake_repo):
    drawer_a, drawer_b = add_place(fake_repo, "Drawer A"), add_place(fake_repo, "Drawer B")
    same = {"name": "Twin House", "item_number": "56.1"}
    in_a = add_item(logged_in, **same, storage_place_id=str(drawer_a))
    in_b = add_item(logged_in, **same, storage_place_id=str(drawer_b))
    loose = [add_item(logged_in, **same) for _ in range(2)]
    extra = fake_repo.add_extra(in_a, {"description": "Cord"})
    moved = fake_repo.add_extra(in_a, {"description": "Cord", "storage_place_id": drawer_b})
    logged_in.post("/tags/new", data={"count": "1", "csrf_token": csrf(logged_in)})
    page = logged_in.get(f"/tags/{only_code(fake_repo)}").get_data(as_text=True).replace("&#39;", "'")
    piece = "Twin House (#56.1) · Dickens' Village"
    cord = "Cord · for Twin House · Dickens' Village"
    assert f'value="item:{in_a}" >{piece} · Drawer A</option>' in page
    assert f'value="item:{in_b}" >{piece} · Drawer B</option>' in page
    for item_id in loose:  # nothing else differs, so the record number from the page's address
        assert f'value="item:{item_id}" >{piece} · record {item_id}</option>' in page
    assert f'value="extra:{extra}" >{cord} · With the piece · Drawer A</option>' in page
    assert f'value="extra:{moved}" >{cord} · Drawer B</option>' in page
