"""HTTP routes."""

from __future__ import annotations

import datetime as dt
import json
import logging
import math
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

from markupsafe import Markup
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)

from . import catalog_match, export, money, photos, scans
from . import tags as tag_rules
from .catalog import list_label
from .places import KIND_SUGGESTIONS, MAX_DEPTH, PlaceTree
from .auth import (
    check_csrf,
    current_user,
    login_required,
    login_user,
    logout_user,
    safe_next_url,
    verify_credentials,
)
from .repository import PAGE_SIZE, TAG_TARGETS, DuplicatePlace, VersionConflict
from .validation import (
    CATEGORIES,
    DEFAULT_VILLAGE,
    ITEM_BOOL_FIELDS,
    ITEM_COLUMNS,
    VILLAGES,
    MEASUREMENT_FIELDS,
    PLACE_FIELDS,
    format_inches,
    SORTS,
    STORAGE_COLUMNS,
    parse_caption,
    parse_extra_form,
    parse_id_list,
    parse_item_form,
    parse_list_filters,
    parse_place_form,
    parse_positive_int,
    parse_settings_form,
    parse_village,
)

log = logging.getLogger("dickens.views")

bp = Blueprint("main", __name__)


def repo() -> Any:
    if "repo" not in g:
        factory = current_app.extensions["dickens_repo_factory"]
        g.repo = factory(current_app.config["DICKENS"])
    return g.repo


def _upload_dir() -> str:
    return current_app.config["DICKENS"].upload_dir


def _max_photo_bytes() -> int:
    return current_app.config["DICKENS"].max_upload_mb * 1024 * 1024


def _item_or_404(item_id: int) -> dict[str, Any]:
    item = repo().get_item(item_id)
    if item is None:
        abort(404)
    return item


def _row_to_form(row: dict[str, Any]) -> dict[str, str]:
    """Turn a database row into the string values an HTML form expects."""
    form: dict[str, str] = {}
    for key in ITEM_COLUMNS:
        value = row.get(key)
        if key in ITEM_BOOL_FIELDS:
            form[key] = "1" if value else ""
        elif value is None:
            form[key] = ""
        elif key in MEASUREMENT_FIELDS and value is not None:
            form[key] = format_inches(value)
        elif isinstance(value, Decimal):
            form[key] = f"{value:.2f}"
        elif isinstance(value, dt.date):
            form[key] = value.isoformat()
        else:
            form[key] = str(value)
    return form


_FIELD_LABELS = {
    "category": "Category", "name": "Name", "item_number": "Item number", "series": "Series",
    "purchased_from": "Bought from", "storage_location": "Location", "storage_tub": "Tub",
    "storage_tray": "Tray", "condition_notes": "Condition notes", "notes": "Notes",
    "year_introduced": "Year introduced", "year_retired": "Year retired", "purchase_date": "Purchase date",
    "price_paid": "Price paid", "estimated_value": "Estimated value", "condition_grade": "Condition",
    "condition_checked_on": "Last checked", "has_original_box": "Original box", "has_sleeve": "Sleeve",
    "on_display": "On display", "height_in": "Height", "width_in": "Width", "depth_in": "Depth",
    "box_height_in": "Box height", "box_width_in": "Box width", "box_depth_in": "Box depth",
    "catalog_id": "Catalog link", "description": "Description", "quantity": "Quantity",
    "storage_place_id": "Storage place", "display_place_id": "Display spot", "village": "Village",
}


def _stale_fields(submitted_version: str | None, row: dict[str, Any], submitted: dict[str, Any],
                  saved: dict[str, Any]) -> list[tuple[str, str]] | None:
    """If the record changed since the form was opened, list the saved values that
    differ from what was submitted. None when the form is up to date (or has no version)."""
    if not submitted_version or not submitted_version.isdigit():
        return None
    if int(submitted_version) == int(row.get("version") or 1):
        return None
    return _changed_fields(submitted, saved)


def _changed_fields(submitted: dict[str, Any], saved: dict[str, Any]) -> list[tuple[str, str]]:
    """The saved values that differ from what was submitted, labelled for the conflict notice."""
    changed = []
    for key, value in saved.items():
        if key in STORAGE_COLUMNS:
            continue  # follows the storage place, never edited on the form
        if key in submitted and submitted[key] != value:
            shown = value
            if key in ITEM_BOOL_FIELDS:
                shown = "Yes" if value else "No"
            elif key in PLACE_FIELDS and value not in (None, ""):
                shown = _place_tree().path_text(int(value)) or value
            elif key == "village":
                shown = VILLAGES.get(str(value), value)
            changed.append((_FIELD_LABELS.get(key, key), "(blank)" if shown in (None, "") else str(shown)))
    return changed or [("(no visible fields)", "only the version number changed")]


def _submitted_version() -> int | None:
    """The version the edit form was opened at, or None for a form without one."""
    raw = request.form.get("version", "")
    return int(raw) if raw.isdigit() else None


def _extra_values(extra: dict[str, Any]) -> dict[str, Any]:
    return {"description": extra["description"], "quantity": extra["quantity"],
            "condition_grade": extra["condition_grade"], "notes": extra["notes"],
            "storage_place_id": extra.get("storage_place_id")}


# -- money -------------------------------------------------------------------------
# Amounts are kept in the currency they were entered in and shown in the site
# currency chosen on the Settings page (see app/money.py).


@bp.app_template_global("money_settings")
def money_settings() -> money.MoneySettings:
    """The site currency and exchange rate, read once per request."""
    if "money_settings" not in g:
        g.money_settings = money.MoneySettings.from_rows(repo().get_settings())
    return g.money_settings


@bp.app_template_global("show_money")
def show_money(amount: Any, currency: str | None) -> dict[str, str]:
    return money.show(amount, currency, money_settings())


@bp.app_template_global("retail")
def retail(entry: dict[str, Any]) -> str:
    return money.retail(entry.get("srp_usd"), entry.get("srp_cad"), money_settings())


@bp.app_template_global("site_money")
def site_money(amount: Any) -> str:
    """An amount already in the site currency (a converted total)."""
    return money.fmt(amount, money_settings().currency, money_settings().currency)


# -- villages ------------------------------------------------------------------
# The village being looked at is kept in the session. The collection list,
# summary, storage and catalog pages show that village only; a piece or place
# page shows whatever village it belongs to.

SESSION_VILLAGE = "village"


@bp.app_template_global("current_village")
def current_village() -> str:
    return parse_village(session.get(SESSION_VILLAGE)) or DEFAULT_VILLAGE


@bp.app_template_global("village_name")
def village_name(village: str | None) -> str:
    return VILLAGES.get(village or DEFAULT_VILLAGE, village or "")


# Where switching village lands: the same section, never a page that belongs to
# the other village (a piece, a place) or a filtered list that would be empty.
_VILLAGE_LANDINGS = {"/items": "main.item_list", "/items/new": "main.item_new", "/storage": "main.storage",
                     "/catalog": "main.catalog_browse", "/summary": "main.summary"}


@bp.post("/village")
@login_required
def village_switch() -> Any:
    check_csrf()
    village = parse_village(request.form.get("village"))
    if village is None:
        abort(400)
    session[SESSION_VILLAGE] = village
    endpoint = _VILLAGE_LANDINGS.get(request.form.get("next", ""), "main.item_list")
    return redirect(url_for(endpoint))


def _place_tree() -> PlaceTree:
    """Every storage place of every village, read once per request."""
    if "place_tree" not in g:
        g.place_tree = PlaceTree(repo().list_places())
    return g.place_tree


def _place_village_errors(data: dict[str, Any], errors: dict[str, str], fields: tuple[str, ...],
                          village: str, tree: PlaceTree) -> None:
    """Record an error for a place that belongs to a different village."""
    for key in fields:
        place_village = tree.village_of(data.get(key)) if data.get(key) is not None else None
        if place_village is not None and place_village != village and key not in errors:
            errors[key] = (f"That place is in {village_name(place_village)}. "
                           f"Choose one in {village_name(village)}.")


def _check_places(data: dict[str, Any], errors: dict[str, str],
                  fields: tuple[str, ...] = PLACE_FIELDS, village: str | None = None,
                  check_village: bool = True) -> None:
    """Record an error for a place that doesn't exist, a storage place used as a
    display spot (or the other way round), or (with check_village) a place in
    another village. The village is the piece's: data["village"] unless given."""
    tree = _place_tree()
    for key in fields:
        place_id = data.get(key)
        if place_id is None:
            continue
        place = tree.get(place_id)
        want_display = key == "display_place_id"
        if place is None:
            errors[key] = "That place no longer exists; choose another."
            data[key] = None
        elif bool(place.get("is_display")) != want_display:
            errors[key] = ("Choose a display spot." if want_display
                           else "Choose a storage place, not a display spot.")
    if check_village:
        _place_village_errors(data, errors, fields, village or data.get("village") or DEFAULT_VILLAGE, tree)


# Template functions (also visible inside imported macros). The places table is
# read only by pages that show a place.
@bp.app_template_global("place_path")
def _place_path(place_id: Any) -> str:
    return _place_tree().path_text(int(place_id)) if place_id not in (None, "") else ""


@bp.app_template_global("place_options")
def _place_options(display: bool | None = None, village: str | None = None) -> list[tuple[int, str]]:
    """Places for a picker: the given village's, or the current village's."""
    return _place_tree().options(display, village or current_village())


def catalog_village_problem(entry_village: str | None, village: str) -> str | None:
    """Why a piece in `village` can't be linked to a catalog entry of `entry_village`."""
    if entry_village is None or entry_village == village:
        return None
    return (f"That catalog entry is from the {village_name(entry_village)} lists; "
            f"this piece is in {village_name(village)}. Pick another entry or remove the link.")


def _check_catalog_link(data: dict[str, Any], errors: dict[str, str]) -> dict[str, Any] | None:
    """Return the linked catalog entry, or record an error if the link points nowhere
    or to an entry of another village."""
    if data.get("catalog_id") is None:
        return None
    entry = repo().get_catalog_item(data["catalog_id"])
    if entry is None:
        errors["catalog_id"] = "That catalog entry no longer exists; pick the piece again."
        data["catalog_id"] = None
        return None
    problem = catalog_village_problem(entry.get("village"), data.get("village") or DEFAULT_VILLAGE)
    if problem:
        errors["catalog_id"] = problem
    return entry


def _form_from_catalog(row: dict[str, Any]) -> dict[str, str]:
    """Form values for a new piece, prefilled from a catalog entry (same fields as the lookup script)."""
    values = {
        "catalog_id": str(row["id"]),
        "village": row.get("village") or current_village(),
        "name": row["name"],
        "item_number": row["item_number"] or "",
        "category": row["default_category"] or "",
        "series": row["series"] or "",
        "year_introduced": str(row["year_issued"]) if row["year_issued"] else "",
        "year_retired": str(row["year_retired"]) if row["year_retired"] else "",
    }
    return values


def _catalog_json(row: dict[str, Any]) -> dict[str, Any]:
    def as_money(value: Any) -> str | None:
        return None if value is None else f"{Decimal(value):.2f}"

    return {
        "id": row["id"],
        "list": row["list_name"],
        "list_label": list_label(row["list_name"]),
        "village": row.get("village"),
        "item_number": row["item_number"],
        "name": row["name"],
        "details": row["details"],
        "series": row["series"],
        "year_issued": row["year_issued"],
        "year_retired": row["year_retired"],
        "is_current": bool(row["is_current"]),
        "listed": bool(row.get("listed", 1)),
        "srp_usd": as_money(row["srp_usd"]),
        "srp_cad": as_money(row["srp_cad"]),
        "category": row["default_category"],
        "parent_name": row["parent_name"],
        "url": url_for("main.catalog_entry", catalog_id=row["id"]),
        "photo_count": int(row.get("photo_count") or 0),
        "thumb_url": (
            url_for("main.catalog_photo_thumb", photo_id=row["photo_id"]) if row.get("photo_id") else None
        ),
    }


def _storage_suggestions() -> dict[str, list[str]]:
    return {"series": repo().distinct_values("series")}


# -- auth --------------------------------------------------------------------


@bp.route("/login", methods=["GET", "POST"])
def login() -> Any:
    if current_user():
        return redirect(url_for("main.item_list"))
    next_url = request.values.get("next", "")
    if request.method == "POST":
        check_csrf()
        throttle = current_app.extensions["dickens_throttle"]
        client = request.remote_addr or "unknown"
        if throttle.is_blocked(client):
            log.warning("Login blocked by throttle for %s", client)
            flash("Too many failed attempts. Wait 15 minutes and try again.", "error")
            return render_template("login.html", next_url=next_url), 429
        username = request.form.get("username", "")[:200]
        password = request.form.get("password", "")[:1000]
        if verify_credentials(username, password):
            throttle.reset(client)
            login_user(username)
            log.info("Login succeeded from %s", client)
            return redirect(safe_next_url(next_url))
        throttle.record_failure(client)
        log.warning("Login failed from %s", client)
        flash("Incorrect username or password.", "error")
        return render_template("login.html", next_url=next_url), 401
    return render_template("login.html", next_url=next_url)


@bp.post("/logout")
@login_required
def logout() -> Any:
    check_csrf()
    logout_user()
    return redirect(url_for("main.login"))


# -- installable app (PWA) ----------------------------------------------------
# These are public: the manifest, service worker and offline page hold no
# collection data, and browsers fetch the manifest without cookies.


@bp.get("/manifest.webmanifest")
def manifest() -> Any:
    response = send_from_directory(current_app.static_folder, "manifest.webmanifest",
                                   mimetype="application/manifest+json", max_age=3600)
    return response


SW_BUILD_PLACEHOLDER = '"__BUILD__"'  # the quoted string literal in sw.js


@bp.get("/sw.js")
def service_worker() -> Any:
    # Served with this deploy's build id as its cache version: any change to the
    # app's files changes sw.js, so phones install it and re-download everything.
    source = (Path(current_app.static_folder) / "sw.js").read_text(encoding="utf-8")
    body = source.replace(SW_BUILD_PLACEHOLDER, '"' + current_app.config["STATIC_BUILD"] + '"', 1)
    response = current_app.response_class(body, mimetype="text/javascript")
    # Always check for a new version so updates reach installed phones promptly.
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Service-Worker-Allowed"] = "/"
    return response


@bp.get("/app")
def offline_app() -> Any:
    """The phone app shell. Public: it contains no data and is cached for offline use;
    the app asks the API for data, which needs a login."""
    response = current_app.make_response(render_template("offline_app.html"))
    response.headers["Cache-Control"] = "no-cache"
    return response


@bp.get("/offline")
def offline() -> Any:
    return render_template("offline.html")


@bp.get("/favicon.ico")
def favicon() -> Any:
    return send_from_directory(current_app.static_folder, "icons/favicon-32.png", mimetype="image/png", max_age=86400)


@bp.get("/healthz")
def healthz() -> Any:
    try:
        ok = repo().ping()
    except Exception:  # noqa: BLE001
        log.exception("Health check failed")
        ok = False
    return ("ok", 200) if ok else ("database unavailable", 503)


# -- items -------------------------------------------------------------------


@bp.get("/")
@login_required
def index() -> Any:
    return redirect(url_for("main.item_list"))


@bp.get("/items")
@login_required
def item_list() -> Any:
    filters = parse_list_filters(request.args)
    filters["village"] = current_village()
    filters["usd_cad_rate"] = money_settings().usd_cad_rate
    items, total = repo().list_items(filters)
    pages = max(math.ceil(total / PAGE_SIZE), 1)

    def page_url(page: int) -> str:
        args = {k: v for k, v in request.args.items() if k != "page" and v}
        args["page"] = str(page)
        return f"{url_for('main.item_list')}?{urlencode(args)}"

    return render_template(
        "items.html",
        items=items,
        total=total,
        filters=filters,
        pages=pages,
        page_url=page_url,
        sorts=SORTS,
    )


@bp.route("/items/new", methods=["GET", "POST"])
@login_required
def item_new() -> Any:
    if request.method == "POST":
        check_csrf()
        data, errors = parse_item_form(request.form, default_village=current_village(),
                                       default_currency=money_settings().currency)
        catalog = _check_catalog_link(data, errors)
        _check_places(data, errors)
        if not errors:
            item_id = repo().create_item(data)
            flash(f"Added “{data['name']}”.", "success")
            return redirect(url_for("main.item_detail", item_id=item_id))
        return (
            render_template(
                "item_form.html", form=request.form, errors=errors, item=None, catalog=catalog,
                suggestions=_storage_suggestions(), owned_count=_owned_count(catalog, data.get("village")),
            ),
            400,
        )
    preset: dict[str, str] = {"category": request.args.get("category", ""), "village": current_village(),
                              "currency": money_settings().currency}
    catalog = None
    catalog_id = parse_positive_int(request.args.get("catalog_id"))
    if catalog_id is not None:
        catalog = repo().get_catalog_item(catalog_id)
        if catalog is not None:
            preset.update(_form_from_catalog(catalog))
    # "Add a piece here" from a place's page.
    for key, arg in (("storage_place_id", "place"), ("display_place_id", "display")):
        place_id = parse_positive_int(request.args.get(arg))
        if place_id is not None:
            preset[key] = str(place_id)
            preset["village"] = _place_tree().village_of(place_id) or preset["village"]
    return render_template(
        "item_form.html", form=preset, errors={}, item=None, catalog=catalog,
        suggestions=_storage_suggestions(), owned_count=_owned_count(catalog, preset["village"]),
    )


def _flash_uploaded() -> None:
    """The upload script reloads with ?uploaded=N after sending N photos one by one."""
    count = parse_positive_int(request.args.get("uploaded"))
    if count is not None and count <= 1000:
        flash(f"Added {count} photo{'' if count == 1 else 's'}.", "success")


def _owned_count(catalog: dict[str, Any] | None, village: str | None) -> int:
    """How many of that village's pieces are already linked to this catalog entry
    (for the Add form's note; the Catalog page and the lookup count the same way)."""
    if catalog is None:
        return 0
    return sum(1 for piece in repo().items_for_catalog(catalog["id"]) if piece["village"] == village)


@bp.get("/items/<int:item_id>")
@login_required
def item_detail(item_id: int) -> Any:
    item = _item_or_404(item_id)
    _flash_uploaded()
    r = repo()
    return render_template(
        "item_detail.html",
        item=item,
        extras=r.list_extras(item_id),
        links=r.list_links(item_id),
        link_candidates=r.link_candidates(item),
        photos=r.list_photos(item_id),
        catalog=r.get_catalog_item(item["catalog_id"]) if item.get("catalog_id") else None,
        catalog_photos=r.list_catalog_photos(item["catalog_id"]) if item.get("catalog_id") else [],
        scans=_scans_for_page(item_id),
        tags=r.tags_for("item", item_id),
        extra_form={},
        extra_errors={},
    )


@bp.route("/items/<int:item_id>/edit", methods=["GET", "POST"])
@login_required
def item_edit(item_id: int) -> Any:
    item = _item_or_404(item_id)
    if request.method == "POST":
        check_csrf()
        data, errors = parse_item_form(request.form, default_village=item["village"],
                                       default_currency=item.get("currency") or money.DEFAULT_CURRENCY)
        catalog = _check_catalog_link(data, errors)
        _check_places(data, errors)
        stale = None if errors else _stale_fields(
            request.form.get("version"), item, _row_to_form(data), _row_to_form(item))
        if not errors and not stale:
            try:
                saved = repo().update_item(item_id, data, expected_version=_submitted_version())
            except VersionConflict:
                # Saved elsewhere between reading the item above and taking the row lock.
                item = _item_or_404(item_id)
                stale = _changed_fields(_row_to_form(data), _row_to_form(item))
            else:
                if not saved:
                    abort(404)
                flash("Changes saved.", "success")
                return redirect(url_for("main.item_detail", item_id=item_id))
        return (
            render_template(
                "item_form.html", form=request.form, errors=errors, item=item, catalog=catalog,
                suggestions=_storage_suggestions(), version=item.get("version"), stale=stale,
            ),
            409 if stale else 400,
        )
    catalog = repo().get_catalog_item(item["catalog_id"]) if item.get("catalog_id") else None
    return render_template(
        "item_form.html", form=_row_to_form(item), errors={}, item=item, catalog=catalog,
        suggestions=_storage_suggestions(), version=item.get("version"),
    )


@bp.route("/items/<int:item_id>/delete", methods=["GET", "POST"])
@login_required
def item_delete(item_id: int) -> Any:
    item = _item_or_404(item_id)
    if request.method == "POST":
        check_csrf()
        filenames = repo().delete_item(item_id)
        if filenames is None:
            abort(404)
        # Files are removed only after the database commit succeeded.
        for filename in filenames:
            if scans.FILENAME_RE.match(filename):
                scans.delete_scan_file(_upload_dir(), filename)
            else:
                photos.delete_photo_file(_upload_dir(), filename)
        flash(f"Deleted “{item['name']}”.", "success")
        return redirect(url_for("main.item_list"))
    return render_template("item_delete.html", item=item)


# -- extras ------------------------------------------------------------------


@bp.post("/items/<int:item_id>/extras")
@login_required
def extra_add(item_id: int) -> Any:
    check_csrf()
    item = _item_or_404(item_id)
    data, errors = parse_extra_form(request.form)
    _check_places(data, errors, ("storage_place_id",), village=item["village"])
    if errors:
        r = repo()
        return (
            render_template(
                "item_detail.html",
                item=item,
                extras=r.list_extras(item_id),
                links=r.list_links(item_id),
                link_candidates=r.link_candidates(item),
                photos=r.list_photos(item_id),
                catalog=r.get_catalog_item(item["catalog_id"]) if item.get("catalog_id") else None,
                catalog_photos=r.list_catalog_photos(item["catalog_id"]) if item.get("catalog_id") else [],
                scans=_scans_for_page(item_id),
        tags=r.tags_for("item", item_id),
                extra_form=request.form,
                extra_errors=errors,
            ),
            400,
        )
    if repo().add_extra(item_id, data) is None:
        abort(404)
    flash(f"Added extra: {data['description']}.", "success")
    return redirect(url_for("main.item_detail", item_id=item_id) + "#extras")


@bp.route("/items/<int:item_id>/extras/<int:extra_id>/edit", methods=["GET", "POST"])
@login_required
def extra_edit(item_id: int, extra_id: int) -> Any:
    item = _item_or_404(item_id)
    extra = repo().get_extra(item_id, extra_id)
    if extra is None:
        abort(404)
    if request.method == "POST":
        check_csrf()
        data, errors = parse_extra_form(request.form)
        _check_places(data, errors, ("storage_place_id",), village=item["village"])
        saved = _extra_values(extra)
        stale = None if errors else _stale_fields(request.form.get("version"), extra, data, saved)
        if not errors and not stale:
            try:
                found = repo().update_extra(item_id, extra_id, data, expected_version=_submitted_version())
            except VersionConflict:
                extra = repo().get_extra(item_id, extra_id)
                if extra is None:
                    abort(404)
                stale = _changed_fields(data, _extra_values(extra))
            else:
                if not found:
                    abort(404)
                flash("Extra updated.", "success")
                return redirect(url_for("main.item_detail", item_id=item_id) + "#extras")
        return render_template("extra_form.html", item=item, extra=extra, form=request.form, errors=errors,
                               tags=repo().tags_for("extra", extra_id),
                               version=extra.get("version"), stale=stale), 409 if stale else 400
    form = {
        "description": extra["description"],
        "quantity": str(extra["quantity"]),
        "condition_grade": extra["condition_grade"] or "",
        "notes": extra["notes"] or "",
        "storage_place_id": str(extra["storage_place_id"]) if extra.get("storage_place_id") else "",
    }
    return render_template("extra_form.html", item=item, extra=extra, form=form, errors={},
                           tags=repo().tags_for("extra", extra_id),
                           version=extra.get("version"))


@bp.post("/items/<int:item_id>/extras/<int:extra_id>/delete")
@login_required
def extra_delete(item_id: int, extra_id: int) -> Any:
    check_csrf()
    if not repo().delete_extra(item_id, extra_id):
        abort(404)
    flash("Extra removed.", "success")
    return redirect(url_for("main.item_detail", item_id=item_id) + "#extras")


# -- links -------------------------------------------------------------------


@bp.post("/items/<int:item_id>/links")
@login_required
def link_add(item_id: int) -> Any:
    check_csrf()
    _item_or_404(item_id)
    other_id = parse_positive_int(request.form.get("other_id"))
    if other_id is None or not repo().add_link(item_id, other_id):
        flash("Pick a piece to link. A building can only be linked to figures or accessories "
              "of the same village.", "error")
    else:
        flash("Linked.", "success")
    return redirect(url_for("main.item_detail", item_id=item_id) + "#links")


@bp.post("/items/<int:item_id>/links/<int:other_id>/delete")
@login_required
def link_delete(item_id: int, other_id: int) -> Any:
    check_csrf()
    if not repo().remove_link(item_id, other_id):
        abort(404)
    flash("Link removed.", "success")
    return redirect(url_for("main.item_detail", item_id=item_id) + "#links")


# -- photos ------------------------------------------------------------------


MAX_PHOTOS_PER_UPLOAD = 20


@dataclass
class _UploadResult:
    added: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)  # (file name, message)
    parent_missing: bool = False


def _store_uploads(add_record: Callable[[str, str | None], int | None]) -> _UploadResult:
    """Save every file in the "photo" field and record each with add_record.

    Stops early (parent_missing) if add_record reports that the piece or
    catalog entry no longer exists.
    """
    result = _UploadResult()
    uploads = [f for f in request.files.getlist("photo") if f and f.filename]
    if not uploads:
        result.errors.append(("", "Choose one or more photos to upload."))
        return result
    if len(uploads) > MAX_PHOTOS_PER_UPLOAD:
        result.errors.append(("", f"Upload at most {MAX_PHOTOS_PER_UPLOAD} photos at a time."))
        return result
    for upload in uploads:
        original = photos.clean_original_name(upload.filename)
        try:
            filename = photos.save_photo(upload.stream, _upload_dir(), _max_photo_bytes())
        except photos.PhotoError as exc:
            result.errors.append((original or "A file", str(exc)))
            continue
        try:
            record_id = add_record(filename, original)
        except Exception:
            photos.delete_photo_file(_upload_dir(), filename)  # don't leave an orphaned file
            raise
        if record_id is None:
            photos.delete_photo_file(_upload_dir(), filename)
            result.parent_missing = True
            return result
        result.added += 1
    return result


def _uploaded(result: _UploadResult, back: str) -> Any:
    """Answer an upload: JSON for the upload script, otherwise flash messages and a redirect."""
    if result.parent_missing:
        abort(404)
    if _wants_json():
        body = {"added": result.added,
                "errors": [{"name": name, "message": message} for name, message in result.errors]}
        return jsonify(body), (200 if result.added or not result.errors else 400)
    for name, message in result.errors:
        flash(f"{name}: {message}" if name else message, "error")
    if result.added:
        flash(f"Added {result.added} photo{'' if result.added == 1 else 's'}.", "success")
    return redirect(back)


def _send_photo(filename: str, thumb: bool) -> Any:
    if not photos.FILENAME_RE.match(filename):
        abort(404)
    name = filename
    if thumb and (Path(_upload_dir()) / photos.thumb_name(filename)).is_file():
        name = photos.thumb_name(filename)  # photos uploaded before thumbnails existed fall back to full size
    response = send_from_directory(_upload_dir(), name, mimetype="image/jpeg", max_age=3600)
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response


@bp.post("/items/<int:item_id>/photos")
@login_required
def photo_add(item_id: int) -> Any:
    check_csrf()
    _item_or_404(item_id)
    result = _store_uploads(lambda filename, original: repo().add_photo(item_id, filename, original))
    return _uploaded(result, url_for("main.item_detail", item_id=item_id) + "#photos")


@bp.app_template_global()
def photo_moves(photos: list[dict[str, Any]], index: int) -> dict[str, str]:
    """The new order (comma-separated ids) for each move button on photo `index`."""
    ids = [int(p["id"]) for p in photos]
    moves: dict[str, str] = {}
    if index > 0:
        earlier = ids[:]
        earlier[index - 1], earlier[index] = earlier[index], earlier[index - 1]
        moves["earlier"] = ",".join(map(str, earlier))
        moves["cover"] = ",".join(map(str, [ids[index], *ids[:index], *ids[index + 1:]]))
    if index < len(ids) - 1:
        later = ids[:]
        later[index + 1], later[index] = later[index], later[index + 1]
        moves["later"] = ",".join(map(str, later))
    return moves


def _wants_json() -> bool:
    """The gallery script posts with fetch and asks for JSON instead of a redirect."""
    return request.accept_mimetypes.best == "application/json"


def _reordered(ok: bool, back: str) -> Any:
    if _wants_json():
        return (jsonify({"ok": True}), 200) if ok else (jsonify({"error": _REORDER_FAILED}), 409)
    flash("Photo order saved." if ok else _REORDER_FAILED, "success" if ok else "error")
    return redirect(back)


_REORDER_FAILED = "The photos changed while you were arranging them. Reload the page and try again."


def _captioned(row: dict[str, Any] | None, error: str | None, back: Callable[[dict[str, Any]], str]) -> Any:
    if row is None:
        abort(404)
    if _wants_json():
        return (jsonify({"error": error}), 400) if error else (jsonify({"caption": row.get("caption")}), 200)
    flash(error or "Caption saved.", "error" if error else "success")
    return redirect(back(row))


@bp.post("/items/<int:item_id>/photos/order")
@login_required
def photo_order(item_id: int) -> Any:
    check_csrf()
    _item_or_404(item_id)
    ids = parse_id_list(request.form.get("order"))
    ok = ids is not None and repo().reorder_photos(item_id, ids)
    return _reordered(ok, url_for("main.item_detail", item_id=item_id) + "#photos")


@bp.post("/photos/<int:photo_id>/caption")
@login_required
def photo_caption(photo_id: int) -> Any:
    check_csrf()
    caption, error = parse_caption(request.form.get("caption"))
    row = repo().get_photo(photo_id) if error else repo().set_photo_caption(photo_id, caption)
    return _captioned(row, error, lambda r: url_for("main.item_detail", item_id=r["item_id"]) + "#photos")


@bp.post("/photos/<int:photo_id>/to-catalog")
@login_required
def photo_to_catalog(photo_id: int) -> Any:
    """Copy one of a piece's photos to the reference photos of its catalog entry."""
    check_csrf()
    r = repo()
    photo = r.get_photo(photo_id)
    if photo is None:
        abort(404)
    item = _item_or_404(photo["item_id"])
    back = url_for("main.item_detail", item_id=item["id"]) + "#photos"
    catalog_id = item.get("catalog_id")
    if not catalog_id or r.get_catalog_item(catalog_id) is None:
        flash("Link this piece to a catalog entry first (Edit → Look up in catalog).", "error")
        return redirect(back)
    if any(photos.same_content(_upload_dir(), photo["filename"], existing["filename"])
           for existing in r.list_catalog_photos(catalog_id)):
        flash("That photo is already one of the catalog entry's reference photos.", "error")
        return redirect(back)
    try:
        filename = photos.copy_photo(_upload_dir(), photo["filename"])
    except photos.PhotoError as exc:
        flash(str(exc), "error")
        return redirect(back)
    try:
        new_id = r.add_catalog_photo(catalog_id, filename, photo.get("original_name"), photo.get("caption"))
    except Exception:
        photos.delete_photo_file(_upload_dir(), filename)
        raise
    if new_id is None:
        photos.delete_photo_file(_upload_dir(), filename)
        abort(404)
    log.info("Copied photo id=%s of item id=%s to catalog id=%s", photo_id, item["id"], catalog_id)
    flash("Added to the catalog entry's reference photos.", "success")
    return redirect(back)


@bp.get("/photos/<int:photo_id>")
@login_required
def photo_file(photo_id: int) -> Any:
    photo = repo().get_photo(photo_id)
    if photo is None:
        abort(404)
    return _send_photo(photo["filename"], thumb=False)


@bp.get("/photos/<int:photo_id>/thumb")
@login_required
def photo_thumb(photo_id: int) -> Any:
    photo = repo().get_photo(photo_id)
    if photo is None:
        abort(404)
    return _send_photo(photo["filename"], thumb=True)


@bp.post("/photos/<int:photo_id>/delete")
@login_required
def photo_delete(photo_id: int) -> Any:
    check_csrf()
    photo = repo().delete_photo(photo_id)
    if photo is None:
        abort(404)
    photos.delete_photo_file(_upload_dir(), photo["filename"])
    flash("Photo removed.", "success")
    return redirect(url_for("main.item_detail", item_id=photo["item_id"]) + "#photos")


# -- 3D scans ----------------------------------------------------------------


def _scans_for_page(item_id: int) -> list[dict[str, Any]]:
    rows = repo().list_scans(item_id)
    if rows and current_app.config.get("MODEL_VIEWER_AVAILABLE"):
        g.needs_3d_viewer = True
    for row in rows:
        row["size_text"] = scans.human_size(int(row["size_bytes"]))
    return rows


@bp.post("/items/<int:item_id>/scans")
@login_required
def scan_add(item_id: int) -> Any:
    check_csrf()
    _item_or_404(item_id)
    uploads = [f for f in request.files.getlist("scan") if f and f.filename]
    if not uploads:
        flash("Choose a 3D scan file to upload.", "error")
        return redirect(url_for("main.item_detail", item_id=item_id) + "#scans")
    max_bytes = current_app.config["DICKENS"].max_scan_mb * 1024 * 1024
    added = 0
    for upload in uploads[:5]:
        original = photos.clean_original_name(upload.filename)
        try:
            filename, size = scans.save_scan(upload.stream, original, _upload_dir(), max_bytes)
        except scans.ScanError as exc:
            flash(f"{original or 'A file'}: {exc}", "error")
            continue
        try:
            scan_id = repo().add_scan(item_id, filename, original, size)
        except Exception:
            scans.delete_scan_file(_upload_dir(), filename)
            raise
        if scan_id is None:
            scans.delete_scan_file(_upload_dir(), filename)
            abort(404)
        added += 1
    if len(uploads) > 5:
        flash("Upload at most 5 scans at a time; the rest were skipped.", "error")
    if added:
        flash(f"Added {added} 3D scan{'' if added == 1 else 's'}.", "success")
    return redirect(url_for("main.item_detail", item_id=item_id) + "#scans")


def _send_scan(scan_id: int, download: bool) -> Any:
    scan = repo().get_scan(scan_id)
    if scan is None or not scans.FILENAME_RE.match(scan["filename"]):
        abort(404)
    response = send_from_directory(
        _upload_dir(), scan["filename"], mimetype=scans.mime_type(scan["filename"]), max_age=3600,
        as_attachment=download, download_name=scans.download_name(scan["original_name"], scan["filename"]),
    )
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response


@bp.get("/scans/<int:scan_id>")
@login_required
def scan_file(scan_id: int) -> Any:
    return _send_scan(scan_id, download=False)


@bp.get("/scans/<int:scan_id>/download")
@login_required
def scan_download(scan_id: int) -> Any:
    return _send_scan(scan_id, download=True)


@bp.post("/scans/<int:scan_id>/delete")
@login_required
def scan_delete(scan_id: int) -> Any:
    check_csrf()
    scan = repo().delete_scan(scan_id)
    if scan is None:
        abort(404)
    scans.delete_scan_file(_upload_dir(), scan["filename"])
    flash("3D scan removed.", "success")
    return redirect(url_for("main.item_detail", item_id=scan["item_id"]) + "#scans")


# -- reference catalog -------------------------------------------------------


@bp.get("/catalog/search")
@login_required
def catalog_search() -> Any:
    query = request.args.get("q", "")
    # The lookup on a piece's form sends the village chosen on the form.
    village = parse_village(request.args.get("village")) or current_village()
    results = repo().search_catalog(query, village=village) if len(query.strip()) >= 2 else []
    # owned_count is only in this lookup (for the Add form's "You already own"
    # note); the phone app's catalog download counts from its own copy instead.
    response = jsonify({"results": [
        {**_catalog_json(row), "owned_count": int(row.get("owned_count") or 0)} for row in results]})
    response.headers["Cache-Control"] = "private, no-store"
    return response


CATALOG_PAGE_SIZE = 100


@bp.get("/catalog")
@login_required
def catalog_browse() -> Any:
    query = " ".join(request.args.get("q", "").split())[:100]
    missing = request.args.get("missing") == "1"
    # "1": entries a piece you own is linked to; "no": the village's lighted pieces you
    # don't own (as the Summary page's progress counts them); anything else: all.
    owned = request.args.get("owned", "")
    if owned not in ("1", "no"):
        owned = ""
    page = parse_positive_int(request.args.get("page")) or 1
    filtered = missing or bool(owned)
    results: list[dict[str, Any]] = []
    total = 0
    if filtered or len(query) >= 2:
        results, total = repo().browse_catalog(query if len(query) >= 2 else "", missing_photos=missing,
                                               owned_only=owned == "1", not_owned=owned == "no",
                                               limit=CATALOG_PAGE_SIZE, offset=(page - 1) * CATALOG_PAGE_SIZE,
                                               village=current_village())
    pages = max(math.ceil(total / CATALOG_PAGE_SIZE), 1)

    def page_url(number: int) -> str:
        args = {k: v for k, v in (("q", query), ("missing", "1" if missing else ""),
                                  ("owned", owned), ("page", str(number))) if v}
        return f"{url_for('main.catalog_browse')}?{urlencode(args)}"

    if (filtered or len(query) >= 2) and page > pages:
        # Past the end (say the only piece on the last page was just added): an empty
        # page would read as "nothing left", so go to the last page that has entries.
        return redirect(page_url(pages))
    # "You own every lighted piece" only when that's why "don't own" is empty, not
    # because "No photos yet" left out the missing pieces that already have photos.
    all_owned = owned == "no" and not results and not query and (
        not missing or repo().browse_catalog(not_owned=True, limit=1, village=current_village())[1] == 0)
    return render_template("catalog.html", query=query, results=results, total=total, missing=missing,
                           owned=owned, filtered=filtered, page=page, pages=pages, page_url=page_url,
                           all_owned=all_owned)


MAX_BULK_FILES = 500


@bp.get("/catalog/bulk")
@login_required
def catalog_bulk() -> Any:
    """Add reference photos to many catalog entries at once, matched by item number."""
    return render_template("catalog_bulk.html", max_mb=current_app.config["DICKENS"].max_upload_mb,
                           max_files=MAX_BULK_FILES)


@bp.post("/catalog/bulk/match")
@login_required
def catalog_bulk_match() -> Any:
    """Which catalog entries do these filenames name? Nothing is uploaded here."""
    check_csrf()
    names = [n[:255] for n in request.form.getlist("name")][:MAX_BULK_FILES]
    index = catalog_match.index_entries(repo().catalog_for_matching())
    matches = []
    for name in names:
        key, entries = catalog_match.match(name, index)
        matches.append({"name": name, "key": key, "entries": [_catalog_json(e) for e in entries]})
    response = jsonify({"matches": matches})
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/catalog/<int:catalog_id>")
@login_required
def catalog_entry(catalog_id: int) -> Any:
    r = repo()
    entry = r.get_catalog_item(catalog_id)
    if entry is None:
        abort(404)
    _flash_uploaded()
    return render_template(
        "catalog_entry.html",
        entry=entry,
        photos=r.list_catalog_photos(catalog_id),
        owned=r.items_for_catalog(catalog_id),
        max_photos=MAX_PHOTOS_PER_UPLOAD,
    )


@bp.post("/catalog/<int:catalog_id>/photos")
@login_required
def catalog_photo_add(catalog_id: int) -> Any:
    check_csrf()
    if repo().get_catalog_item(catalog_id) is None:
        abort(404)
    result = _store_uploads(lambda filename, original: repo().add_catalog_photo(catalog_id, filename, original))
    return _uploaded(result, url_for("main.catalog_entry", catalog_id=catalog_id) + "#photos")


@bp.post("/catalog/<int:catalog_id>/photos/order")
@login_required
def catalog_photo_order(catalog_id: int) -> Any:
    check_csrf()
    if repo().get_catalog_item(catalog_id) is None:
        abort(404)
    ids = parse_id_list(request.form.get("order"))
    ok = ids is not None and repo().reorder_catalog_photos(catalog_id, ids)
    return _reordered(ok, url_for("main.catalog_entry", catalog_id=catalog_id) + "#photos")


@bp.post("/catalog-photos/<int:photo_id>/caption")
@login_required
def catalog_photo_caption(photo_id: int) -> Any:
    check_csrf()
    caption, error = parse_caption(request.form.get("caption"))
    row = repo().get_catalog_photo(photo_id) if error else repo().set_catalog_photo_caption(photo_id, caption)
    return _captioned(row, error, lambda r: url_for("main.catalog_entry", catalog_id=r["catalog_id"]) + "#photos")


@bp.get("/catalog-photos/<int:photo_id>")
@login_required
def catalog_photo_file(photo_id: int) -> Any:
    photo = repo().get_catalog_photo(photo_id)
    if photo is None:
        abort(404)
    return _send_photo(photo["filename"], thumb=False)


@bp.get("/catalog-photos/<int:photo_id>/thumb")
@login_required
def catalog_photo_thumb(photo_id: int) -> Any:
    photo = repo().get_catalog_photo(photo_id)
    if photo is None:
        abort(404)
    return _send_photo(photo["filename"], thumb=True)


@bp.post("/catalog-photos/<int:photo_id>/delete")
@login_required
def catalog_photo_delete(photo_id: int) -> Any:
    check_csrf()
    photo = repo().delete_catalog_photo(photo_id)
    if photo is None:
        abort(404)
    photos.delete_photo_file(_upload_dir(), photo["filename"])
    flash("Photo removed.", "success")
    return redirect(url_for("main.catalog_entry", catalog_id=photo["catalog_id"]) + "#photos")


# -- summaries ---------------------------------------------------------------


@bp.get("/storage")
@login_required
def storage() -> Any:
    tree = _place_tree()
    village = current_village()
    totals: dict[int, dict[str, int]] = {}
    for row, _depth in tree.walk(village=village):
        sub = tree.descendants(int(row["id"]))
        totals[int(row["id"])] = {
            key: sum(int(tree.by_id[i].get(key) or 0) for i in sub) for key in ("items", "displayed", "extras")}
    return render_template("storage.html", tree=tree, roots=tree.roots(village), totals=totals,
                           unplaced=repo().count_unplaced(village))


def _place_or_404(place_id: int) -> dict[str, Any]:
    place = _place_tree().get(place_id)
    if place is None:
        abort(404)
    return place


def _place_form_values(place: dict[str, Any]) -> dict[str, str]:
    return {"name": place["name"], "kind": place.get("kind") or "",
            "parent_id": str(place["parent_id"]) if place.get("parent_id") else "",
            "is_display": "1" if place.get("is_display") else "", "notes": place.get("notes") or ""}


@bp.get("/places/<int:place_id>")
@login_required
def place_detail(place_id: int) -> Any:
    tree = _place_tree()
    place = _place_or_404(place_id)
    contents = repo().place_contents(tree.descendants(place_id))
    return render_template("place_detail.html", place=place, tree=tree, contents=contents,
                           tags=repo().tags_for("place", place_id),
                           depth=tree.depth(place_id),
                           children=[tree.by_id[c] for c in tree.children.get(place_id, [])])


def _place_form_page(place: dict[str, Any] | None, form: Any, errors: dict[str, str], status: int = 200) -> Any:
    tree = _place_tree()
    # A place can't move inside itself or a place within it, or into another village.
    excluded = set(tree.descendants(int(place["id"]))) if place else set()
    if place:
        village = tree.village_of(int(place["id"]))
    else:  # "Add a place inside" from a place's page: the parent's village
        village = tree.village_of(parse_positive_int(str(form.get("parent_id") or ""))) or current_village()
    parents = [(pid, text) for pid, text in tree.options(village=village) if pid not in excluded]
    return render_template("place_form.html", place=place, form=form, errors=errors, parents=parents,
                           kinds=KIND_SUGGESTIONS, village=village), status


@bp.route("/places/new", methods=["GET", "POST"])
@login_required
def place_new() -> Any:
    if request.method == "GET":
        parent_id = parse_positive_int(request.args.get("parent"))
        parent = _place_tree().get(parent_id)
        form = {"parent_id": str(parent_id) if parent else "",
                "is_display": "1" if parent and parent.get("is_display") else ""}
        return _place_form_page(None, form, {})
    check_csrf()
    data, errors = parse_place_form(request.form)
    data["village"] = current_village()  # a place inside another takes its parent's village
    tree = _place_tree()
    if data["parent_id"] is not None and data["parent_id"] not in tree:
        errors["parent_id"] = "That place no longer exists; choose another."
    elif data["parent_id"] is not None and tree.depth(data["parent_id"]) >= MAX_DEPTH:
        errors["parent_id"] = f"Places can be nested at most {MAX_DEPTH} levels deep."
    if not errors:
        try:
            new_id = repo().create_place(data)
        except DuplicatePlace:
            errors["name"] = "There is already a place with this name there."
        else:
            if new_id is None:
                errors["parent_id"] = "That place no longer exists; choose another."
            else:
                flash(f"Added “{data['name']}”.", "success")
                return redirect(url_for("main.place_detail", place_id=new_id))
    return _place_form_page(None, request.form, errors, 400)


@bp.route("/places/<int:place_id>/edit", methods=["GET", "POST"])
@login_required
def place_edit(place_id: int) -> Any:
    place = repo().get_place(place_id)
    if place is None:
        abort(404)
    if request.method == "GET":
        return _place_form_page(place, _place_form_values(place), {})
    check_csrf()
    data, errors = parse_place_form(request.form)
    if not errors:
        try:
            problem = repo().update_place(place_id, data)
        except DuplicatePlace:
            errors["name"] = "There is already a place with this name there."
        else:
            if problem == "missing":
                abort(404)
            if problem:
                errors["is_display" if "display spot" in problem else "parent_id"] = problem
            else:
                flash("Place saved.", "success")
                return redirect(url_for("main.place_detail", place_id=place_id))
    return _place_form_page(place, request.form, errors, 400)


@bp.post("/places/<int:place_id>/delete")
@login_required
def place_delete(place_id: int) -> Any:
    check_csrf()
    place = _place_or_404(place_id)
    problem = repo().delete_place(place_id)
    if problem == "missing":
        abort(404)
    if problem:
        flash(problem, "error")
        return redirect(url_for("main.place_detail", place_id=place_id))
    flash(f"Deleted “{place['name']}”.", "success")
    parent = place.get("parent_id")
    return redirect(url_for("main.place_detail", place_id=parent) if parent else url_for("main.storage"))


@bp.get("/inventory")
@login_required
def inventory() -> Any:
    """A printable inventory for insurance: every piece with its photo, details,
    condition, storage and values, with totals. Optional filters narrow it."""
    args = request.args
    village_arg = args.get("village", "")
    all_villages = village_arg == "all"
    village = None if all_villages else (parse_village(village_arg) or current_village())
    place_options = _place_tree().options(village=village)  # every village's places for "all"
    place = parse_positive_int(args.get("place"))
    if place not in {value for value, _ in place_options}:
        place = None  # a place from another village (the village was just switched) or one that's gone
    filters: dict[str, Any] = {
        "village": village,
        "category": args.get("category") if args.get("category") in CATEGORIES else None,
        "place": place,
        "valued_only": args.get("valued") == "1",
        "sort": "name",
        "page": 1,
    }
    items, _ = repo().list_items(filters, page_size=None)
    settings = money_settings()
    totals = {field: money.total(items, field, settings) for field in ("estimated_value", "price_paid")}
    valued = sum(1 for item in items if item.get("estimated_value") is not None)
    return render_template(
        "inventory.html", items=items, totals=totals, valued=valued, filters=filters,
        all_villages=all_villages, village=village, place_options=place_options,
        prepared_on=dt.date.today(),
    )


@bp.get("/summary")
@login_required
def summary() -> Any:
    summary_data = repo().collection_summary(current_village())
    settings = money_settings()
    rows = summary_data.get("money", [])
    by_category = {
        category: {field: money.total([r for r in rows if r["category"] == category], field, settings)
                   for field in ("total_paid", "total_value")}
        for category in {r["category"] for r in rows}
    }
    overall = {field: money.total(rows, field, settings) for field in ("total_paid", "total_value")}
    return render_template("summary.html", summary=summary_data, money_overall=overall,
                           money_by_category=by_category, progress=repo().catalog_progress(current_village()))


# -- settings ------------------------------------------------------------------


def _settings_form(settings: money.MoneySettings) -> dict[str, str]:
    return {"currency": settings.currency,
            "usd_cad_rate": f"{settings.usd_cad_rate.normalize():f}" if settings.usd_cad_rate else ""}


@bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings_page() -> Any:
    current = money_settings()
    if request.method == "GET":
        return render_template("settings.html", form=_settings_form(current), errors={}, settings=current)
    check_csrf()
    data, errors = parse_settings_form(request.form)
    if errors:
        return render_template("settings.html", form=request.form, errors=errors, settings=current), 400
    values: dict[str, str | None] = {"currency": data["currency"]}
    rate = data["usd_cad_rate"]
    if rate is None:
        values.update(usd_cad_rate=None, usd_cad_rate_set_on=None)
    elif rate != current.usd_cad_rate:
        values.update(usd_cad_rate=f"{rate.normalize():f}", usd_cad_rate_set_on=dt.date.today().isoformat())
    repo().save_settings(values)
    log.info("Site currency set to %s", data["currency"])
    flash("Settings saved.", "success")
    return redirect(url_for("main.settings_page"))


# -- export ------------------------------------------------------------------

_EXPORTS = {
    "collection.json": "application/json",
    "pieces.csv": "text/csv",
    "extras.csv": "text/csv",
    "photos-and-scans.zip": "application/zip",
}


@bp.get("/export/<name>")
@login_required
def export_file(name: str) -> Any:
    mimetype = _EXPORTS.get(name)
    if mimetype is None:
        abort(404)
    now = dt.datetime.now().replace(microsecond=0)
    data = repo().export_data()
    stem, ext = name.rsplit(".", 1)
    download = f"dickens-village-{stem}-{now:%Y-%m-%d}.{ext}"
    if name == "collection.json":
        body: Any = json.dumps(export.collection_json(data, now), indent=2, ensure_ascii=False)
    elif name == "pieces.csv":
        body = export.pieces_csv(data)
    elif name == "extras.csv":
        body = export.extras_csv(data)
    else:
        body = export.zip_stream(data, _upload_dir(), now)
    log.info("Export %s: %d pieces", name, len(data["items"]))
    response = current_app.response_class(body, mimetype=mimetype)
    if name.endswith(".csv") or name.endswith(".json"):
        response.charset = "utf-8"
    response.headers["Content-Disposition"] = f'attachment; filename="{download}"'
    response.headers["Cache-Control"] = "private, no-store"
    return response


# -- tags (QR labels and NFC tags) -------------------------------------------------
# A tag's QR code and NFC tag hold the same link, /t/<code>. Opening it shows
# the piece, extra or place the tag is on; a blank tag opens its own page, where
# it can be put on something.


def _tag_base() -> str:
    """The address printed in tag links: PUBLIC_BASE_URL, or the one this page was opened at."""
    return current_app.config["DICKENS"].public_base_url or request.url_root.rstrip("/")


@bp.app_template_global("tag_link")
def tag_link(code: str) -> str:
    return tag_rules.tag_url(_tag_base(), code)


@bp.app_template_global("tag_qr")
def tag_qr(code: str) -> Markup:
    # segno writes the SVG itself from the link; nothing a person typed goes into it.
    return Markup(tag_rules.qr_svg(tag_link(code)))  # noqa: S704


def _tag_kind(tag: dict[str, Any]) -> str | None:
    return next((kind for kind, (column, _table) in TAG_TARGETS.items() if tag.get(column)), None)


@bp.app_template_global("tag_target_url")
def tag_target_url(tag: dict[str, Any]) -> str | None:
    """The page a tag opens, or None for a blank tag."""
    if tag.get("item_id"):
        return url_for("main.item_detail", item_id=tag["item_id"])
    if tag.get("extra_id"):
        return url_for("main.item_detail", item_id=tag["extra_item_id"]) + f"#extra-{tag['extra_id']}"
    if tag.get("place_id"):
        return url_for("main.place_detail", place_id=tag["place_id"])
    return None


@bp.app_template_global("tag_lines")
def tag_lines(tag: dict[str, Any]) -> dict[str, str]:
    """What a tag is on, in words: title, detail and where it belongs."""
    tree = _place_tree()
    if tag.get("item_id"):
        return {"title": tag["item_name"] or "", "detail": f"#{tag['item_number']}" if tag.get("item_number") else "",
                "where": tree.path_text(tag.get("item_place_id"))}
    if tag.get("extra_id"):
        where = tree.path_text(tag.get("extra_place_id")) or tree.path_text(tag.get("extra_item_place_id"))
        return {"title": tag["extra_description"] or "", "detail": f"for {tag['extra_item_name']}",
                "where": where if tag.get("extra_place_id") else (f"With the piece · {where}" if where else "")}
    if tag.get("place_id"):
        path = tree.path(tag["place_id"])
        return {"title": tree.path_text(tag["place_id"], start=max(len(path) - 1, 0)),
                "detail": tree.path_text(tag["place_id"])
                if len(path) > 1 else "", "where": "Display spot" if path and path[-1].get("is_display") else ""}
    return {"title": "Blank tag", "detail": "", "where": ""}


def _tag_or_404(code: str) -> dict[str, Any]:
    normal = tag_rules.normalize_code(code)
    tag = repo().get_tag(normal) if normal else None
    if tag is None:
        abort(404, description="There is no tag with that code in this collection. "
                               "Check the code on the label, or make a new tag.")
    return tag


@bp.get("/t/<code>")
@login_required
def tag_scan(code: str) -> Any:
    """Where a scanned QR label or tapped NFC tag lands."""
    tag = _tag_or_404(code)
    target = tag_target_url(tag)
    if target is None:
        flash("This tag is blank. Choose what it's on.", "success")
        return redirect(url_for("main.tag_detail", code=tag["code"]))
    return redirect(target)


def _back_to_target(kind: str, target_id: int) -> str:
    if kind == "item":
        return url_for("main.item_detail", item_id=target_id) + "#tags"
    if kind == "place":
        return url_for("main.place_detail", place_id=target_id) + "#tags"
    extra = next((e for e in repo().piece_choices() if e["kind"] == "extra" and e["id"] == target_id), None)
    if extra is None:
        return url_for("main.tag_list")
    return url_for("main.extra_edit", item_id=extra["item_id"], extra_id=target_id) + "#tags"


def _target_from_form() -> tuple[str, int] | None:
    """kind and target_id fields, or one "kind:id" value (from the tag page's picker)."""
    kind, raw_id = request.form.get("kind", ""), request.form.get("target_id", "")
    if not kind and ":" in request.form.get("target", ""):
        kind, raw_id = request.form["target"].split(":", 1)
    target_id = parse_positive_int(raw_id)
    if kind not in TAG_TARGETS or target_id is None:
        return None
    return kind, target_id


@bp.post("/tags/new")
@login_required
def tag_new() -> Any:
    """Make a tag for a piece, extra or place, or (no target) a batch of blank tags."""
    check_csrf()
    target = _target_from_form()
    if target is None:
        count = parse_positive_int(request.form.get("count")) or 0
        if not 1 <= count <= tag_rules.MAX_BLANK_TAGS:
            flash(f"Make between 1 and {tag_rules.MAX_BLANK_TAGS} blank tags at a time.", "error")
            return redirect(url_for("main.tag_list"))
        codes = repo().create_tags(count) or []
        flash(f"Made {len(codes)} blank tag{'' if len(codes) == 1 else 's'}. Print their labels below.", "success")
        return redirect(url_for("main.labels", codes=",".join(codes)))
    kind, target_id = target
    codes = repo().create_tags(1, kind, target_id)
    if codes is None:
        abort(404)
    flash(f"Made tag {codes[0]}.", "success")
    return redirect(_back_to_target(kind, target_id))


def _attach(code: str, kind: str, target_id: int) -> str | None:
    """Put the tag on the target. Returns an error message, or None when done."""
    tag = repo().get_tag(code)
    if tag is None:
        return "There is no tag with that code in this collection."
    status = repo().attach_tag(code, kind, target_id)
    if status == "missing_tag":
        return "There is no tag with that code in this collection."
    if status == "missing_target":
        abort(404)
    before = tag_lines(tag)["title"] if _tag_kind(tag) else None
    moved = f" It was on “{before}” before." if before and tag_target_url(tag) else ""
    flash(f"Tag {code} attached.{moved}", "success")
    return None


@bp.post("/tags/attach")
@login_required
def tag_attach_by_code() -> Any:
    """Attach a tag (typed in from its label) to the piece, extra or place whose page this is."""
    check_csrf()
    target = _target_from_form()
    if target is None:
        abort(400)
    code = tag_rules.normalize_code(request.form.get("code"))
    error = "Type the 8-character code printed under the QR code." if code is None else _attach(code, *target)
    if error:
        flash(error, "error")
    return redirect(_back_to_target(*target))


TAGS_PER_PAGE = 100


@bp.get("/tags")
@login_required
def tag_list() -> Any:
    blank_only = request.args.get("blank") == "1"
    page = parse_positive_int(request.args.get("page")) or 1
    tags, total = repo().list_tags(blank_only=blank_only, limit=TAGS_PER_PAGE, offset=(page - 1) * TAGS_PER_PAGE)
    pages = max(math.ceil(total / TAGS_PER_PAGE), 1)

    def page_url(number: int) -> str:
        return url_for("main.tag_list", page=number, **({"blank": "1"} if blank_only else {}))

    return render_template("tags.html", tags=tags, total=total, page=page, pages=pages, page_url=page_url,
                           blank_only=blank_only, max_blank=tag_rules.MAX_BLANK_TAGS)


def _labelled_choices(tree: PlaceTree) -> list[dict[str, Any]]:
    """Every piece and extra for the tag page's picker. Copies of a piece can share a name and
    number, so each is shown with where it's stored, and its record number if that matches too."""
    choices = repo().piece_choices()
    for c in choices:
        where = tree.path_text(c["storage_place_id"])
        if c["kind"] == "item":
            parts = [f"{c['name']} (#{c['item_number']})" if c["item_number"] else c["name"], village_name(c["village"])]
        else:
            parts = [c["description"], f"for {c['item_name']}", village_name(c["village"])]
            if not where and (kept := tree.path_text(c["item_place_id"])):
                where = f"With the piece · {kept}"
        c["label"] = " · ".join([*parts, where] if where else parts)
    seen = Counter((c["kind"], c["label"]) for c in choices)
    for c in choices:
        if seen[c["kind"], c["label"]] > 1:
            c["label"] += f" · record {c['id']}"
    return choices


@bp.get("/tags/<code>")
@login_required
def tag_detail(code: str) -> Any:
    tag = _tag_or_404(code)
    if code != tag["code"]:
        return redirect(url_for("main.tag_detail", code=tag["code"]))
    tree = _place_tree()
    # Every village's places; the village is named so same-named places can be told apart.
    places = [(pid, f"{text} · {village_name(tree.village_of(pid))}") for pid, text in tree.options(None, None)]
    return render_template("tag_detail.html", tag=tag, kind=_tag_kind(tag), choices=_labelled_choices(tree),
                           places=places, base_from_setting=bool(
                               current_app.config["DICKENS"].public_base_url))


@bp.post("/tags/<code>/attach")
@login_required
def tag_attach(code: str) -> Any:
    check_csrf()
    tag = _tag_or_404(code)
    target = _target_from_form()
    if target is None:
        flash("Choose a piece, extra or place.", "error")
        return redirect(url_for("main.tag_detail", code=tag["code"]))
    error = _attach(tag["code"], *target)
    if error:
        flash(error, "error")
        return redirect(url_for("main.tag_detail", code=tag["code"]))
    return redirect(_back_to_target(*target))


@bp.post("/tags/<code>/detach")
@login_required
def tag_detach(code: str) -> Any:
    check_csrf()
    tag = _tag_or_404(code)
    repo().detach_tag(tag["code"])
    flash(f"Tag {tag['code']} is blank now. Attach it to something else, or keep it for later.", "success")
    return redirect(url_for("main.tag_detail", code=tag["code"]))


@bp.post("/tags/<code>/note")
@login_required
def tag_note(code: str) -> Any:
    check_csrf()
    tag = _tag_or_404(code)
    note, error = tag_rules.parse_note(request.form.get("note"))
    if error:
        flash(error, "error")
    else:
        repo().set_tag_note(tag["code"], note)
        flash("Note saved.", "success")
    back = request.form.get("back", "")
    return redirect(safe_next_url(back) if back else url_for("main.tag_detail", code=tag["code"]))


@bp.post("/tags/<code>/delete")
@login_required
def tag_delete(code: str) -> Any:
    check_csrf()
    tag = _tag_or_404(code)
    repo().delete_tag(tag["code"])
    flash(f"Deleted tag {tag['code']}. Its label or NFC tag no longer opens anything.", "success")
    return redirect(url_for("main.tag_list"))


def _label_size() -> tag_rules.LabelSize:
    """The chosen size: a preset ("size=2x1"), or size=custom with w and h in inches."""
    raw = request.args.get("size", "")
    if raw == "custom":
        raw = f"{request.args.get('w', '').strip()}x{request.args.get('h', '').strip()}"
    size = tag_rules.parse_label_size(raw) or tag_rules.parse_label_size(tag_rules.DEFAULT_LABEL_SIZE)
    assert size is not None
    return size


@bp.get("/labels")
@login_required
def labels() -> Any:
    """Labels to print, one per page, sized for a label printer such as a Rollo."""
    codes = tag_rules.parse_codes(request.args.get("codes"))
    if codes is None:
        abort(404, description="No labels to print. Open a piece, extra or place and print from its Tags section.")
    tags = repo().get_tags(codes)
    if not tags:
        abort(404, description="Those tags no longer exist.")
    size = _label_size()
    custom = size.key not in {key for key, _ in tag_rules.LABEL_PRESETS}
    return render_template("labels.html", tags=tags, size=size, layout=tag_rules.label_metrics(size).layout,
                           presets=tag_rules.LABEL_PRESETS, custom=custom,
                           codes=",".join(t["code"] for t in tags),
                           base_from_setting=bool(current_app.config["DICKENS"].public_base_url))


@bp.get("/labels.css")
@login_required
def labels_css() -> Any:
    """The page size and layout for one label size (a stylesheet, as the CSP allows no inline styles)."""
    size = _label_size()
    m = tag_rules.label_metrics(size)
    body = render_template("labels.css", w=float(size.width), h=float(size.height), pad=m.pad, qr=m.qr,
                           text_pt=m.text_pt, small_pt=m.small_pt)
    response = current_app.response_class(body, mimetype="text/css")
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response
