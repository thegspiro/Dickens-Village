import datetime as dt
from decimal import Decimal

from app.validation import (
    ITEM_COLUMNS,
    item_number_digits,
    parse_extra_form,
    parse_item_form,
    parse_list_filters,
    parse_place_form,
    parse_positive_int,
)


def valid_form(**overrides):
    form = {"category": "building", "name": "Scrooge & Marley Counting House"}
    form.update(overrides)
    return form


def test_minimal_item_is_valid_and_has_every_column():
    data, errors = parse_item_form(valid_form())
    assert errors == {}
    assert set(data) == set(ITEM_COLUMNS)
    assert data["storage_tub"] is None
    assert data["has_original_box"] is False


def test_name_and_category_required():
    _, errors = parse_item_form({})
    assert "name" in errors and "category" in errors


def test_unknown_category_and_condition_rejected():
    _, errors = parse_item_form(valid_form(category="spaceship", condition_grade="shiny"))
    assert "category" in errors and "condition_grade" in errors


def test_old_storage_fields_are_only_read_for_older_phone_apps():
    form = valid_form(storage_location="  Basement   shelf 2 ", storage_tub=" 3 ", storage_tray="Top")
    data, errors = parse_item_form(form)
    assert errors == {}
    assert (data["storage_location"], data["storage_tub"], data["storage_tray"]) == (None, None, None)
    data, errors = parse_item_form(form, legacy_storage=True)
    assert errors == {}
    assert (data["storage_location"], data["storage_tub"], data["storage_tray"]) == ("Basement shelf 2", "3", "Top")


def test_text_length_limits():
    _, errors = parse_item_form(valid_form(storage_tub="x" * 61), legacy_storage=True)
    assert "storage_tub" in errors
    _, errors = parse_item_form(valid_form(name="x" * 201))
    assert "name" in errors


def test_place_fields():
    data, errors = parse_item_form(valid_form(storage_place_id=" 12 ", display_place_id=""))
    assert errors == {} and data["storage_place_id"] == 12 and data["display_place_id"] is None
    _, errors = parse_item_form(valid_form(storage_place_id="abc", display_place_id="-1"))
    assert "storage_place_id" in errors and "display_place_id" in errors


def test_place_form():
    data, errors = parse_place_form({"name": "  Drawer   3 ", "kind": "Drawer", "parent_id": "4", "is_display": "1"})
    assert errors == {}
    assert data == {"name": "Drawer 3", "kind": "Drawer", "parent_id": 4, "is_display": True, "notes": None}
    _, errors = parse_place_form({"name": "", "kind": "x" * 41, "parent_id": "top"})
    assert set(errors) == {"name", "kind", "parent_id"}


def test_money_parsing():
    data, errors = parse_item_form(valid_form(price_paid="$1,250.5", estimated_value="80"))
    assert errors == {}
    assert data["price_paid"] == Decimal("1250.50")
    assert data["estimated_value"] == Decimal("80.00")


def test_money_rejects_negative_nan_and_three_decimals():
    for bad in ("-1", "NaN", "Infinity", "1.005", "abc", "100000000"):
        _, errors = parse_item_form(valid_form(price_paid=bad))
        assert "price_paid" in errors, bad


def test_money_takes_a_decimal_comma_and_only_real_thousands_commas():
    # A phone keypad whose decimal key is a comma types 12,50; it once saved as 1,250.00.
    for typed, saved in (("12,50", "12.50"), ("12,5", "12.50"), (",75", "0.75"), ("$45,00", "45.00"),
                         ("1,250", "1250.00"), ("1,234,567.89", "1234567.89"), ("$ 1,250.5", "1250.50"),
                         ("45", "45.00"), ("45.5", "45.50")):
        data, errors = parse_item_form(valid_form(price_paid=typed))
        assert errors == {} and data["price_paid"] == Decimal(saved), typed
    # Commas that are neither a decimal comma nor thousands are refused, never dropped.
    for bad in ("12,5000", "1,2,3", "12,50.5", "1,25,0", "1,2345", ",", "12,"):
        _, errors = parse_item_form(valid_form(price_paid=bad))
        assert errors.get("price_paid") == "Enter an amount like 45.00.", bad


def test_years_validated_and_ordered():
    _, errors = parse_item_form(valid_form(year_introduced="1990", year_retired="1985"))
    assert "year_retired" in errors
    _, errors = parse_item_form(valid_form(year_introduced="85"))
    assert "year_introduced" in errors
    _, errors = parse_item_form(valid_form(year_introduced="1850"))
    assert "year_introduced" in errors
    data, errors = parse_item_form(valid_form(year_introduced="1986", year_retired="1995"))
    assert errors == {} and data["year_introduced"] == 1986


def test_dates_validated():
    future = (dt.date.today() + dt.timedelta(days=2)).isoformat()
    _, errors = parse_item_form(valid_form(purchase_date=future, condition_checked_on="2026-13-01"))
    assert "purchase_date" in errors and "condition_checked_on" in errors
    data, errors = parse_item_form(valid_form(condition_checked_on="2026-11-01"))
    assert errors == {} and data["condition_checked_on"] == dt.date(2026, 11, 1)


def test_checkboxes():
    data, _ = parse_item_form(valid_form(has_original_box="1", on_display="on"))
    assert data["has_original_box"] is True and data["on_display"] is True and data["has_sleeve"] is False


def test_extra_form():
    data, errors = parse_extra_form({"description": "Light cord", "quantity": "2", "condition_grade": "good"})
    assert errors == {} and data == {"description": "Light cord", "quantity": 2, "condition_grade": "good", "notes": None,
                                     "storage_place_id": None}
    data, errors = parse_extra_form({"description": "Light cord", "storage_place_id": "7"})
    assert errors == {} and data["storage_place_id"] == 7
    data, errors = parse_extra_form({"description": "Bulb"})
    assert errors == {} and data["quantity"] == 1
    _, errors = parse_extra_form({"description": "", "quantity": "0"})
    assert "description" in errors and "quantity" in errors
    _, errors = parse_extra_form({"description": "x", "quantity": "-3"})
    assert "quantity" in errors


def test_list_filters_drop_invalid_values():
    f = parse_list_filters({"category": "'; DROP TABLE items;--", "sort": "id; DELETE", "page": "-4",
                            "has_extras": "maybe", "storage_tub": " 3 "})
    assert f["category"] is None and f["sort"] == "name" and f["page"] == 1
    assert f["has_extras"] is None and f["storage_tub"] == "3"


def test_parse_positive_int():
    assert parse_positive_int("12") == 12
    for bad in (None, "", "0", "-1", "1.5", "abc", "99999999999"):
        assert parse_positive_int(bad) is None


def test_tomorrow_allowed_for_timezone_slack_but_not_later():
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    _, errors = parse_item_form(valid_form(condition_checked_on=tomorrow))
    assert "condition_checked_on" not in errors
    later = (dt.date.today() + dt.timedelta(days=2)).isoformat()
    _, errors = parse_item_form(valid_form(condition_checked_on=later))
    assert "condition_checked_on" in errors


def test_item_number_digits_only_for_number_shaped_searches():
    assert item_number_digits("5658351") == "5658351"
    assert item_number_digits("56-58351") == "5658351"
    assert item_number_digits("56 58351") == "5658351"
    assert item_number_digits("56.58351") == "5658351"
    # Words mean a name search: never match on item-number digits.
    assert item_number_digits("12 Days") is None
    assert item_number_digits("Tub 3") is None
    assert item_number_digits("7") is None  # one digit is too broad
    assert item_number_digits("") is None and item_number_digits(None) is None
    assert item_number_digits("..--") is None
