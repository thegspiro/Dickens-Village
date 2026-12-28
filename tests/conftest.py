"""Shared fixtures. Unit tests use an in-memory FakeRepository that implements
the same interface as MySQLRepository; the real SQL is covered by
tests/integration against a MySQL container."""

from __future__ import annotations

import datetime as dt
import io
import itertools
import re
from typing import Any

import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.catalog import PROGRESS_LISTS
from app.config import load_config
from app.places import PlaceTree, legacy_path
from app.repository import DuplicatePlace, VersionConflict
from app.validation import STORAGE_COLUMNS, item_number_digits

ADMIN_USER = "gabriel"
ADMIN_PASSWORD = "correct horse battery staple"
_HASH = generate_password_hash(ADMIN_PASSWORD)


class FakeRepository:
    def __init__(self) -> None:
        self.items: dict[int, dict[str, Any]] = {}
        self.extras: dict[int, dict[str, Any]] = {}
        self.links: set[tuple[int, int]] = set()
        self.photos: dict[int, dict[str, Any]] = {}
        self.catalog: dict[int, dict[str, Any]] = {}
        self.catalog_photos: dict[int, dict[str, Any]] = {}
        self.scans: dict[int, dict[str, Any]] = {}
        self.places: dict[int, dict[str, Any]] = {}
        self.tags: dict[str, dict[str, Any]] = {}
        self.settings: dict[str, str] = {"currency": "USD"}
        self._ids = itertools.count(1)
        self.closed = 0

    def close(self) -> None:
        self.closed += 1

    def ping(self) -> bool:
        return True

    def _with_counts(self, item: dict[str, Any]) -> dict[str, Any]:
        row = dict(item)
        row["extras_count"] = sum(e["quantity"] for e in self.extras.values() if e["item_id"] == item["id"])
        photos = self.list_photos(item["id"])
        row["cover_photo_id"] = photos[0]["id"] if photos else None
        return row

    @staticmethod
    def _ordered(rows: Any) -> list[dict[str, Any]]:
        return sorted(rows, key=lambda p: (p.get("sort_order", 0), p["id"]))

    @staticmethod
    def _reorder(rows: list[dict[str, Any]], photo_ids: list[int]) -> bool:
        if sorted(photo_ids) != sorted(p["id"] for p in rows):
            return False
        by_id = {p["id"]: p for p in rows}
        for position, photo_id in enumerate(photo_ids):
            by_id[photo_id]["sort_order"] = position
        return True

    def list_items(self, filters: dict[str, Any], page_size: int | None = 50) -> tuple[list[dict[str, Any]], int]:
        rows = [self._with_counts(i) for i in self.items.values()]
        if filters.get("valued_only"):
            rows = [r for r in rows if r.get("estimated_value") is not None]
        if filters.get("village"):
            rows = [r for r in rows if r.get("village", "dickens") == filters["village"]]
        if filters.get("q"):
            q = filters["q"].lower()
            digits = item_number_digits(filters["q"])

            def number_matches(r: dict[str, Any]) -> bool:
                stored = re.sub(r"[.\- ]", "", r.get("item_number") or "")
                return bool(digits) and digits in stored

            rows = [r for r in rows if number_matches(r)
                    or any(q in (r.get(k) or "").lower() for k in ("name", "item_number", "series"))]
        for col in ("category", "condition_grade", *STORAGE_COLUMNS):
            if filters.get(col):
                rows = [r for r in rows if r.get(col) == filters[col]]
        if filters.get("has_extras") == "yes":
            rows = [r for r in rows if r["extras_count"]]
        elif filters.get("has_extras") == "no":
            rows = [r for r in rows if not r["extras_count"]]
        if filters.get("on_display") in ("yes", "no"):
            rows = [r for r in rows if bool(r["on_display"]) == (filters["on_display"] == "yes")]
        if filters.get("exact_storage"):
            for col in STORAGE_COLUMNS:
                if not filters.get(col):
                    rows = [r for r in rows if not r.get(col)]
        if filters.get("unstored"):
            rows = [r for r in rows if not r.get("storage_place_id")]
        if filters.get("place"):
            tree = self._tree()
            ids = set(tree.descendants(filters["place"])) if filters["place"] in tree else set()
            rows = [r for r in rows if r.get("storage_place_id") in ids]
        rows.sort(key=lambda r: (r["name"], r["id"]))
        return rows, len(rows)

    def get_item(self, item_id: int) -> dict[str, Any] | None:
        item = self.items.get(item_id)
        return self._with_counts(item) if item else None

    def _tree(self) -> PlaceTree:
        return PlaceTree(self.places.values())

    def _apply_storage(self, data: dict[str, Any]) -> dict[str, Any]:
        """Same rules as MySQLRepository._apply_storage."""
        data = dict(data)
        data.setdefault("village", "dickens")
        if data.pop("_legacy_storage", False):
            parent = None
            for name, kind in legacy_path(*(data.get(c) for c in STORAGE_COLUMNS)):
                found = next((p["id"] for p in self.places.values()
                              if p["parent_id"] == parent and p["village"] == data["village"]
                              and p["name"].lower() == name.lower()), None)
                parent = found or self.create_place({"parent_id": parent, "name": name, "kind": kind,
                                                     "village": data["village"]})
            data["storage_place_id"] = parent
        legacy = self._tree().legacy(data.get("storage_place_id"))
        data.update(zip(STORAGE_COLUMNS, legacy))
        return data

    def create_item(self, data: dict[str, Any]) -> int:
        data = self._apply_storage(data)
        new_id = next(self._ids)
        now = dt.datetime(2026, 11, 19, 12, 0)
        self.items[new_id] = {**data, "id": new_id, "created_at": now, "updated_at": now, "version": 1,
                              "client_uuid": None}
        return new_id

    def update_item(self, item_id: int, data: dict[str, Any], expected_version: int | None = None) -> bool:
        if item_id not in self.items:
            return False
        if expected_version is not None and self.items[item_id]["version"] != expected_version:
            raise VersionConflict(item_id)
        self.items[item_id].update(self._apply_storage(data))
        self.items[item_id]["version"] += 1
        return True

    # sync support
    def get_item_by_client_uuid(self, client_uuid: str) -> dict[str, Any] | None:
        return next((dict(i) for i in self.items.values() if i.get("client_uuid") == client_uuid), None)

    def create_item_from_client(self, data: dict[str, Any], client_uuid: str) -> tuple[int, bool]:
        existing = self.get_item_by_client_uuid(client_uuid)
        if existing:
            return existing["id"], False
        new_id = self.create_item(data)
        self.items[new_id]["client_uuid"] = client_uuid
        return new_id, True

    def patch_item(self, item_id, resolve):
        row = self.items.get(item_id)
        if row is None:
            return "missing", None, None
        status, payload = resolve(dict(row))
        if status != "ok":
            return status, payload, dict(row)
        self.update_item(item_id, payload)
        return "ok", None, dict(self.items[item_id])

    def snapshot(self) -> dict[str, list[dict[str, Any]]]:
        return {"items": [dict(i) for i in self.items.values()],
                "extras": [dict(e) for e in self.extras.values()],
                "photos": [{"id": p["id"], "item_id": p["item_id"], "client_uuid": p.get("client_uuid"),
                            "caption": p.get("caption")}
                           for p in sorted(self.photos.values(),
                                           key=lambda p: (p["item_id"], p.get("sort_order", 0), p["id"]))],
                "scans": [{"id": s["id"], "item_id": s["item_id"]} for s in self.scans.values()],
                "places": [dict(p) for p in self.places.values()]}

    def snapshot_etag(self) -> str:
        return "/".join(str(x) for x in (
            len(self.items), sum(i["version"] for i in self.items.values()), max(self.items, default=0),
            len(self.extras), sum(e.get("version", 1) for e in self.extras.values()), max(self.extras, default=0),
            len(self.photos), sum(self.photos), len(self.scans), sum(self.scans),
            hash(tuple((p["id"], p["parent_id"], p["name"], p.get("kind"), p.get("is_display"))
                       for p in self.places.values()))))

    def catalog_all(self) -> list[dict[str, Any]]:
        return [self._catalog_with_photos(r) for r in self.catalog.values()]

    def catalog_etag(self) -> str:
        return f"{len(self.catalog)}/{len(self.catalog_photos)}/{sum(self.catalog_photos)}"

    def _forget_tag_target(self, column: str, ids: set[int]) -> None:
        for tag in self.tags.values():
            if tag.get(column) in ids:
                tag[column] = None

    def delete_item(self, item_id: int) -> list[str] | None:
        if item_id not in self.items:
            return None
        self._forget_tag_target("item_id", {item_id})
        self._forget_tag_target("extra_id", {e["id"] for e in self.extras.values() if e["item_id"] == item_id})
        del self.items[item_id]
        self.extras = {k: v for k, v in self.extras.items() if v["item_id"] != item_id}
        self.links = {l for l in self.links if item_id not in l}
        names = [p["filename"] for p in self.photos.values() if p["item_id"] == item_id]
        names += [s["filename"] for s in self.scans.values() if s["item_id"] == item_id]
        self.photos = {k: v for k, v in self.photos.items() if v["item_id"] != item_id}
        self.scans = {k: v for k, v in self.scans.items() if v["item_id"] != item_id}
        return names

    def distinct_values(self, column: str) -> list[str]:
        return sorted({i[column] for i in self.items.values() if i.get(column)})

    def list_extras(self, item_id: int) -> list[dict[str, Any]]:
        return [e for e in self.extras.values() if e["item_id"] == item_id]

    def get_extra(self, item_id: int, extra_id: int) -> dict[str, Any] | None:
        e = self.extras.get(extra_id)
        return e if e and e["item_id"] == item_id else None

    def add_extra(self, item_id: int, data: dict[str, Any]) -> int | None:
        if item_id not in self.items:
            return None
        new_id = next(self._ids)
        self.extras[new_id] = {"storage_place_id": None, **data, "id": new_id, "item_id": item_id, "version": 1,
                               "client_uuid": None}
        return new_id

    def update_extra(self, item_id: int, extra_id: int, data: dict[str, Any],
                     expected_version: int | None = None) -> bool:
        if not self.get_extra(item_id, extra_id):
            return False
        if expected_version is not None and self.extras[extra_id]["version"] != expected_version:
            raise VersionConflict(extra_id)
        self.extras[extra_id].update(data)
        self.extras[extra_id]["version"] += 1
        return True

    def add_extra_from_client(self, item_id, data, client_uuid):
        existing = next((e for e in self.extras.values() if e.get("client_uuid") == client_uuid), None)
        if existing:
            return existing["id"], False
        new_id = self.add_extra(item_id, data)
        if new_id is None:
            return None, False
        self.extras[new_id]["client_uuid"] = client_uuid
        return new_id, True

    def patch_extra(self, item_id, extra_id, resolve):
        row = self.get_extra(item_id, extra_id)
        if row is None:
            return "missing", None, None
        status, payload = resolve(dict(row))
        if status != "ok":
            return status, payload, dict(row)
        self.update_extra(item_id, extra_id, payload)
        return "ok", None, dict(self.extras[extra_id])

    def delete_extra(self, item_id: int, extra_id: int) -> bool:
        if not self.get_extra(item_id, extra_id):
            return False
        self._forget_tag_target("extra_id", {extra_id})
        del self.extras[extra_id]
        return True

    def list_links(self, item_id: int) -> list[dict[str, Any]]:
        ids = [b if a == item_id else a for a, b in self.links if item_id in (a, b)]
        return [self.items[i] for i in ids]

    def link_candidates(self, item: dict[str, Any]) -> list[dict[str, Any]]:
        linked = {i["id"] for i in self.list_links(item["id"])}
        want_building = item["category"] != "building"
        return [
            i for i in self.items.values()
            if (i["category"] == "building") == want_building and i["id"] not in linked
            and i["village"] == item["village"]
        ]

    def add_link(self, id_a: int, id_b: int) -> bool:
        if id_a == id_b or id_a not in self.items or id_b not in self.items:
            return False
        if self.items[id_a]["village"] != self.items[id_b]["village"]:
            return False
        cats = {i: self.items[i]["category"] for i in (id_a, id_b)}
        buildings = [i for i, c in cats.items() if c == "building"]
        if len(buildings) != 1:
            return False
        b = buildings[0]
        self.links.add((b, id_b if b == id_a else id_a))
        return True

    def remove_link(self, id_a: int, id_b: int) -> bool:
        before = len(self.links)
        self.links -= {(id_a, id_b), (id_b, id_a)}
        return len(self.links) < before

    def list_photos(self, item_id: int) -> list[dict[str, Any]]:
        return self._ordered(p for p in self.photos.values() if p["item_id"] == item_id)

    def reorder_photos(self, item_id: int, photo_ids: list[int]) -> bool:
        return item_id in self.items and self._reorder(self.list_photos(item_id), photo_ids)

    def set_photo_caption(self, photo_id: int, caption: str | None) -> dict[str, Any] | None:
        photo = self.photos.get(photo_id)
        if photo is None:
            return None
        photo["caption"] = caption
        return dict(photo)

    def get_photo(self, photo_id: int) -> dict[str, Any] | None:
        return self.photos.get(photo_id)

    def add_photo(self, item_id: int, filename: str, original_name: str | None,
                  client_uuid: str | None = None, caption: str | None = None) -> int | None:
        if item_id not in self.items:
            return None
        new_id = next(self._ids)
        self.photos[new_id] = {"id": new_id, "item_id": item_id, "filename": filename,
                               "original_name": original_name, "client_uuid": client_uuid,
                               "sort_order": len(self.list_photos(item_id)), "caption": caption}
        return new_id

    def change_photo_caption(self, photo_id, base, caption):
        photo = self.photos.get(photo_id)
        if photo is None:
            return "missing", None
        if photo.get("caption") == caption:
            return "ok", dict(photo)
        if photo.get("caption") != base:
            return "conflict", dict(photo)
        photo["caption"] = caption
        return "ok", dict(photo)

    def list_scans(self, item_id: int) -> list[dict[str, Any]]:
        return [dict(s) for s in self.scans.values() if s["item_id"] == item_id]

    def get_scan(self, scan_id: int) -> dict[str, Any] | None:
        return self.scans.get(scan_id)

    def add_scan(self, item_id, filename, original_name, size_bytes):
        if item_id not in self.items:
            return None
        new_id = next(self._ids)
        self.scans[new_id] = {"id": new_id, "item_id": item_id, "filename": filename, "original_name": original_name,
                              "size_bytes": size_bytes, "created_at": dt.datetime(2026, 11, 22, 9, 0)}
        return new_id

    def delete_scan(self, scan_id: int) -> dict[str, Any] | None:
        return self.scans.pop(scan_id, None)

    def get_photo_by_client_uuid(self, client_uuid: str) -> dict[str, Any] | None:
        return next((p for p in self.photos.values() if p.get("client_uuid") == client_uuid), None)

    def delete_photo(self, photo_id: int) -> dict[str, Any] | None:
        return self.photos.pop(photo_id, None)

    def add_catalog(self, **fields: Any) -> int:
        new_id = next(self._ids)
        row = {
            "id": new_id, "source_key": f"k{new_id}", "parent_key": None,
            "list_name": "lighted", "village": None, "item_number": None, "name": "", "details": None,
            "series": None, "year_issued": None, "year_retired": None, "is_current": 0, "listed": 1,
            "srp_usd": None, "srp_cad": None, "default_category": None,
            "parent_name": None, "parent_item_number": None,
        }
        row.update(fields)
        self.catalog[new_id] = row
        return new_id

    def search_catalog(self, query: str, limit: int = 15, village: str | None = None) -> list[dict[str, Any]]:
        q = query.strip().lower()
        if len(q) < 2:
            return []
        digits = "".join(ch for ch in q if ch.isdigit())
        hits = []
        for row in self.catalog.values():
            if not row.get("listed", 1):
                continue
            if village is not None and row.get("village") not in (None, village):
                continue
            number = (row["item_number"] or "").lower()
            if q in number or q in row["name"].lower() or (len(digits) >= 2 and digits in number.replace(".", "")):
                rank = 0 if number == q else 1 if number.startswith(q) else 2 if q in number else 3
                hits.append((rank, number, row["id"], row))
        def owned(catalog_id: int) -> int:
            return sum(1 for i in self.items_for_catalog(catalog_id) if village is None or i["village"] == village)

        return [{**self._catalog_with_photos(h[3]), "owned_count": owned(h[3]["id"])}
                for h in sorted(hits, key=lambda h: h[:3])][:limit]

    def _owns_entry_or_part(self, row: dict[str, Any], village: str | None) -> bool:
        linked = {i.get("catalog_id") for i in self.items.values() if village is None or i["village"] == village}
        return any(c["id"] in linked for c in self.catalog.values()
                   if c["id"] == row["id"] or c.get("parent_key") == row["source_key"])

    def _progress_entries(self, village: str | None) -> list[dict[str, Any]]:
        villages = [village] if village else list(PROGRESS_LISTS)
        return [r for r in self.catalog.values()
                if r.get("village") in villages and r["list_name"] == PROGRESS_LISTS.get(r.get("village"))
                and r.get("parent_key") is None and r.get("listed", 1)]

    def catalog_progress(self, village: str) -> dict[str, int]:
        progress = {"total": 0, "owned": 0, "retired_total": 0, "retired_owned": 0,
                    "current_total": 0, "current_owned": 0}
        if village in PROGRESS_LISTS:
            for row in self._progress_entries(village):
                kind = "current" if row["is_current"] else "retired"
                progress[f"{kind}_total"] += 1
                progress[f"{kind}_owned"] += int(self._owns_entry_or_part(row, village))
            progress["total"] = progress["retired_total"] + progress["current_total"]
            progress["owned"] = progress["retired_owned"] + progress["current_owned"]
        unlinked = sum(1 for i in self.items.values()
                       if i["village"] == village and i.get("category") == "building" and not i.get("catalog_id"))
        return {**progress, "unlinked_buildings": unlinked}

    def browse_catalog(self, query: str = "", missing_photos: bool = False, owned_only: bool = False,
                       limit: int = 100, offset: int = 0, village: str | None = None, not_owned: bool = False
                       ) -> tuple[list[dict[str, Any]], int]:
        owned = {}
        for item in self.items.values():
            if item.get("catalog_id") and (village is None or item["village"] == village):
                owned[item["catalog_id"]] = owned.get(item["catalog_id"], 0) + 1
        if query:
            hits = self.search_catalog(query, limit=10_000, village=village)
            listed_hits = {r["id"] for r in hits}
            if not_owned:  # a piece's name finds its set
                sets = {r["parent_key"] for r in hits if r.get("parent_key")}
                listed_hits |= {r["id"] for r in self.catalog.values() if r["source_key"] in sets}
            q = query.strip().lower()
            rows = [r for r in self.catalog.values()
                    if r["id"] in listed_hits or (not r.get("listed", 1) and r["id"] in owned
                                                  and (q in (r["item_number"] or "").lower() or q in r["name"].lower()))]
        else:
            rows = list(self.catalog.values())
        rows = [r for r in rows if r.get("listed", 1) or ((missing_photos or owned_only) and r["id"] in owned)]
        if village is not None:
            rows = [r for r in rows if r.get("village") in (None, village)]
        if missing_photos:
            rows = [r for r in rows if not self.list_catalog_photos(r["id"])]
        if owned_only:
            rows = [r for r in rows if r["id"] in owned]
        if not_owned:
            missing = {r["id"] for r in self._progress_entries(village)
                       if not self._owns_entry_or_part(r, village)}
            rows = [r for r in rows if r["id"] in missing]
        rows.sort(key=lambda r: (r.get("parent_name") is not None, r["item_number"] is None, r["item_number"] or "", r["id"]))

        def counted(row: dict[str, Any]) -> dict[str, Any]:
            parts = [c["id"] for c in self.catalog.values()
                     if c.get("parent_key") == row["source_key"] and (c.get("listed", 1) or c["id"] in owned)]
            return {**self._catalog_with_photos(row), "owned_count": owned.get(row["id"], 0),
                    "part_count": len(parts), "parts_owned": sum(1 for p in parts if p in owned)}
        return [counted(r) for r in rows[offset:offset + limit]], len(rows)

    def catalog_for_matching(self) -> list[dict[str, Any]]:
        owned = {i.get("catalog_id") for i in self.items.values()}
        return [self._catalog_with_photos(r) for r in self.catalog.values()
                if r["item_number"] and (r.get("listed", 1) or r["id"] in owned)]

    def _catalog_with_photos(self, row: dict[str, Any]) -> dict[str, Any]:
        ids = [p["id"] for p in self.list_catalog_photos(row["id"])]
        return {**row, "photo_id": ids[0] if ids else None, "photo_count": len(ids)}

    def get_catalog_item(self, catalog_id: int) -> dict[str, Any] | None:
        row = self.catalog.get(catalog_id)
        return self._catalog_with_photos(row) if row else None

    def list_catalog_photos(self, catalog_id: int) -> list[dict[str, Any]]:
        return self._ordered(p for p in self.catalog_photos.values() if p["catalog_id"] == catalog_id)

    def reorder_catalog_photos(self, catalog_id: int, photo_ids: list[int]) -> bool:
        return catalog_id in self.catalog and self._reorder(self.list_catalog_photos(catalog_id), photo_ids)

    def set_catalog_photo_caption(self, photo_id: int, caption: str | None) -> dict[str, Any] | None:
        photo = self.catalog_photos.get(photo_id)
        if photo is None:
            return None
        photo["caption"] = caption
        return dict(photo)

    def get_catalog_photo(self, photo_id: int) -> dict[str, Any] | None:
        return self.catalog_photos.get(photo_id)

    def add_catalog_photo(self, catalog_id: int, filename: str, original_name: str | None,
                          caption: str | None = None) -> int | None:
        if catalog_id not in self.catalog:
            return None
        new_id = next(self._ids)
        self.catalog_photos[new_id] = {"id": new_id, "catalog_id": catalog_id, "filename": filename,
                                       "original_name": original_name,
                                       "sort_order": len(self.list_catalog_photos(catalog_id)), "caption": caption}
        return new_id

    def delete_catalog_photo(self, photo_id: int) -> dict[str, Any] | None:
        return self.catalog_photos.pop(photo_id, None)

    def items_for_catalog(self, catalog_id: int) -> list[dict[str, Any]]:
        return sorted((i for i in self.items.values() if i.get("catalog_id") == catalog_id), key=lambda i: i["name"])

    def count_unplaced(self, village: str | None = None) -> int:
        return sum(1 for i in self.items.values()
                   if not i.get("storage_place_id") and (village is None or i["village"] == village))

    def list_places(self) -> list[dict[str, Any]]:
        out = []
        for p in self.places.values():
            out.append({**p,
                        "items": sum(1 for i in self.items.values() if i.get("storage_place_id") == p["id"]),
                        "displayed": sum(1 for i in self.items.values() if i.get("display_place_id") == p["id"]),
                        "extras": sum(1 for e in self.extras.values() if e.get("storage_place_id") == p["id"])})
        return out

    def get_place(self, place_id: int) -> dict[str, Any] | None:
        p = self.places.get(place_id)
        return dict(p) if p else None

    def _name_taken(self, village: str, parent_id: int | None, name: str, except_id: int | None = None) -> bool:
        return any(p["village"] == village and p["parent_id"] == parent_id and p["name"].lower() == name.lower()
                   and p["id"] != except_id for p in self.places.values())

    def create_place(self, data: dict[str, Any]) -> int | None:
        if data.get("parent_id") is not None and data["parent_id"] not in self.places:
            return None
        village = (self.places[data["parent_id"]]["village"] if data.get("parent_id") is not None
                   else data.get("village") or "dickens")
        if self._name_taken(village, data.get("parent_id"), data["name"]):
            raise DuplicatePlace()
        new_id = next(self._ids)
        self.places[new_id] = {"id": new_id, "village": village, "parent_id": data.get("parent_id"), "name": data["name"],
                               "kind": data.get("kind"), "is_display": int(bool(data.get("is_display"))),
                               "notes": data.get("notes")}
        return new_id

    def update_place(self, place_id: int, data: dict[str, Any]) -> str | None:
        tree = self._tree()
        if place_id not in tree:
            return "missing"
        problem = tree.move_problem(place_id, data.get("parent_id"))
        if problem:
            return problem
        to_display = bool(data.get("is_display"))
        if to_display != bool(self.places[place_id].get("is_display")):
            if to_display and (any(i.get("storage_place_id") == place_id for i in self.items.values())
                               or any(e.get("storage_place_id") == place_id for e in self.extras.values())):
                return "Pieces or extras are stored here. Move them before making this a display spot."
            if not to_display and any(i.get("display_place_id") == place_id for i in self.items.values()):
                return "Pieces have this as their display spot. Change theirs before making it a storage place."
        if self._name_taken(self.places[place_id]["village"], data.get("parent_id"), data["name"], except_id=place_id):
            raise DuplicatePlace()
        self.places[place_id].update({k: data.get(k) for k in ("parent_id", "name", "kind", "notes")},
                                     is_display=int(bool(data.get("is_display"))))
        tree = self._tree()
        for item in self.items.values():
            if item.get("storage_place_id") in tree.descendants(place_id):
                item.update(zip(STORAGE_COLUMNS, tree.legacy(item["storage_place_id"])))
        return None

    def delete_place(self, place_id: int) -> str | None:
        if place_id not in self.places:
            return "missing"
        used = (any(p["parent_id"] == place_id for p in self.places.values())
                or any(place_id in (i.get("storage_place_id"), i.get("display_place_id")) for i in self.items.values())
                or any(e.get("storage_place_id") == place_id for e in self.extras.values()))
        if used:
            return "Only an empty place can be deleted. Move what's in it first."
        self._forget_tag_target("place_id", {place_id})
        del self.places[place_id]
        return None

    def place_contents(self, place_ids: list[int]) -> dict[str, list[dict[str, Any]]]:
        ids = set(place_ids)
        by_name = lambda rows: sorted(rows, key=lambda r: (r["name"], r["id"]))  # noqa: E731
        return {
            "stored": by_name(dict(i) for i in self.items.values() if i.get("storage_place_id") in ids),
            "displayed": by_name(dict(i) for i in self.items.values() if i.get("display_place_id") in ids),
            "extras": [{**e, "item_name": self.items[e["item_id"]]["name"],
                        "on_display": self.items[e["item_id"]]["on_display"]}
                       for e in self.extras.values() if e.get("storage_place_id") in ids],
        }

    # -- tags ---------------------------------------------------------------------

    _TAG_COLUMNS = {"item": "item_id", "extra": "extra_id", "place": "place_id"}

    def _tag_row(self, tag: dict[str, Any]) -> dict[str, Any]:
        """Same shape as MySQLRepository's tag rows (what the tag is on, joined in)."""
        row = dict(tag)
        item = self.items.get(tag.get("item_id"))
        extra = self.extras.get(tag.get("extra_id"))
        extra_item = self.items.get(extra["item_id"]) if extra else None
        row.update(item_name=item and item["name"], item_number=item and item.get("item_number"),
                   item_village=item and item.get("village"), item_place_id=item and item.get("storage_place_id"),
                   extra_description=extra and extra["description"], extra_item_id=extra and extra["item_id"],
                   extra_place_id=extra and extra.get("storage_place_id"),
                   extra_item_name=extra_item and extra_item["name"],
                   extra_item_place_id=extra_item and extra_item.get("storage_place_id"))
        return row

    def _target_exists(self, kind: str, target_id: int) -> bool:
        return target_id in {"item": self.items, "extra": self.extras, "place": self.places}[kind]

    def create_tags(self, count: int, kind: str | None = None, target_id: int | None = None) -> list[str] | None:
        from app.tags import new_code

        if kind and not self._target_exists(kind, target_id):
            return None
        codes = []
        for _ in range(count):
            code = new_code()
            while code in self.tags:
                code = new_code()
            self.tags[code] = {"id": next(self._ids), "code": code, "item_id": None, "extra_id": None,
                               "place_id": None, "note": None, "created_at": dt.datetime(2026, 12, 1, 9, 0)}
            if kind:
                self.tags[code][self._TAG_COLUMNS[kind]] = target_id
            codes.append(code)
        return codes

    def tags_for(self, kind: str, target_id: int) -> list[dict[str, Any]]:
        column = self._TAG_COLUMNS[kind]
        return [self._tag_row(t) for t in sorted(self.tags.values(), key=lambda t: t["id"]) if t[column] == target_id]

    def get_tag(self, code: str) -> dict[str, Any] | None:
        tag = self.tags.get(code)
        return self._tag_row(tag) if tag else None

    def get_tags(self, codes: list[str]) -> list[dict[str, Any]]:
        return [self._tag_row(self.tags[c]) for c in codes if c in self.tags]

    def list_tags(self, blank_only: bool = False, limit: int = 100,
                  offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        rows = sorted(self.tags.values(), key=lambda t: -t["id"])
        if blank_only:
            rows = [t for t in rows if not (t["item_id"] or t["extra_id"] or t["place_id"])]
        return [self._tag_row(t) for t in rows[offset:offset + limit]], len(rows)

    def attach_tag(self, code: str, kind: str, target_id: int) -> str:
        if code not in self.tags:
            return "missing_tag"
        if not self._target_exists(kind, target_id):
            return "missing_target"
        self.tags[code].update(item_id=None, extra_id=None, place_id=None)
        self.tags[code][self._TAG_COLUMNS[kind]] = target_id
        return "ok"

    def detach_tag(self, code: str) -> bool:
        if code not in self.tags:
            return False
        self.tags[code].update(item_id=None, extra_id=None, place_id=None)
        return True

    def set_tag_note(self, code: str, note: str | None) -> bool:
        if code not in self.tags:
            return False
        self.tags[code]["note"] = note
        return True

    def delete_tag(self, code: str) -> bool:
        return self.tags.pop(code, None) is not None

    def piece_choices(self) -> list[dict[str, Any]]:
        pieces = sorted(self.items.values(), key=lambda i: (i["name"], i["id"]))
        extras = sorted(self.extras.values(), key=lambda e: (self.items[e["item_id"]]["name"], e["description"]))
        return ([{"kind": "item", "id": i["id"], "name": i["name"], "item_number": i.get("item_number"),
                  "village": i.get("village"), "storage_place_id": i.get("storage_place_id")} for i in pieces]
                + [{"kind": "extra", "id": e["id"], "item_id": e["item_id"], "description": e["description"],
                    "item_name": self.items[e["item_id"]]["name"], "village": self.items[e["item_id"]].get("village"),
                    "storage_place_id": e.get("storage_place_id"),
                    "item_place_id": self.items[e["item_id"]].get("storage_place_id")}
                   for e in extras])

    def export_data(self) -> dict[str, list[dict[str, Any]]]:
        added = dt.datetime(2026, 11, 19, 12, 0)
        items = []
        for row in sorted(self.items.values(), key=lambda r: r["id"]):
            entry = self.catalog.get(row.get("catalog_id")) if row.get("catalog_id") else None
            items.append({**row, "catalog_item_number": entry and entry["item_number"],
                          "catalog_name": entry and entry["name"]})
        photos = [{"created_at": added, "sort_order": 0, "caption": None, **p}
                  for p in sorted(self.photos.values(), key=lambda p: (p["item_id"], p.get("sort_order", 0), p["id"]))]
        scans = [{"created_at": added, **sc} for sc in sorted(self.scans.values(), key=lambda x: x["id"])]
        catalog_photos = [{"created_at": added, "sort_order": 0, "caption": None, **p,
                           "item_number": self.catalog[p["catalog_id"]]["item_number"],
                           "name": self.catalog[p["catalog_id"]]["name"]}
                          for p in sorted(self.catalog_photos.values(), key=lambda p: (p["catalog_id"], p["id"]))]
        return {"items": items, "extras": sorted(self.extras.values(), key=lambda e: (e["item_id"], e["id"])),
                "places": [dict(p) for p in sorted(self.places.values(), key=lambda p: p["id"])],
                "tags": [dict(t) for t in sorted(self.tags.values(), key=lambda t: t["id"])],
                "links": [{"building_id": b, "item_id": i} for b, i in sorted(self.links)],
                "photos": photos, "scans": scans, "catalog_photos": catalog_photos}

    def get_settings(self) -> dict[str, str]:
        return dict(self.settings)

    def save_settings(self, values: dict[str, str | None]) -> None:
        for name, value in values.items():
            if value is None:
                self.settings.pop(name, None)
            else:
                self.settings[name] = value

    def collection_summary(self, village: str | None = None) -> dict[str, Any]:
        items = [i for i in self.items.values() if village is None or i["village"] == village]
        ids = {i["id"] for i in items}
        by_category: dict[str, dict[str, Any]] = {}
        by_condition: dict[Any, dict[str, Any]] = {}
        money: dict[tuple[str, str], dict[str, Any]] = {}
        for i in items:
            key = (i["category"], i.get("currency") or "USD")
            row = money.setdefault(key, {"category": key[0], "currency": key[1], "total_paid": 0, "total_value": 0})
            row["total_paid"] += i.get("price_paid") or 0
            row["total_value"] += i.get("estimated_value") or 0
            cat = by_category.setdefault(i["category"], {
                "category": i["category"], "item_count": 0, "total_paid": 0, "total_value": 0})
            cat["item_count"] += 1
            cat["total_paid"] += i.get("price_paid") or 0
            cat["total_value"] += i.get("estimated_value") or 0
            grade = i.get("condition_grade")
            by_condition.setdefault(grade, {"condition_grade": grade, "item_count": 0})["item_count"] += 1
        return {
            "money": [money[k] for k in sorted(money)],
            "by_category": [by_category[k] for k in sorted(by_category)],
            "by_condition": sorted(by_condition.values(),
                                   key=lambda r: (r["condition_grade"] is None, r["condition_grade"] or "")),
            "totals": {"item_count": len(items), "total_paid": 0, "total_value": 0,
                       "on_display": 0, "with_box": 0,
                       "extras_count": sum(1 for e in self.extras.values() if e["item_id"] in ids)},
        }


def add_place(repo: FakeRepository, name: str, parent: int | None = None, kind: str | None = None,
              display: bool = False, village: str = "dickens") -> int:
    place_id = repo.create_place({"parent_id": parent, "name": name, "kind": kind, "is_display": display,
                                  "village": village})
    assert place_id is not None
    return place_id


def make_env(tmp_path: Any) -> dict[str, str]:
    return {
        "SECRET_KEY": "x" * 48,
        "ADMIN_USERNAME": ADMIN_USER,
        "ADMIN_PASSWORD_HASH": _HASH,
        "COOKIE_SECURE": "false",
        "UPLOAD_DIR": str(tmp_path / "uploads"),
        "MAX_UPLOAD_MB": "2",
        "DB_HOST": "unused",
        "DB_NAME": "unused",
        "DB_USER": "unused",
        "DB_PASSWORD": "unused",
    }


@pytest.fixture
def fake_repo() -> FakeRepository:
    return FakeRepository()


@pytest.fixture
def app(tmp_path: Any, fake_repo: FakeRepository) -> Any:
    application = create_app(load_config(make_env(tmp_path)), repo_factory=lambda _cfg: fake_repo)
    application.config["TESTING"] = True
    return application


@pytest.fixture
def client(app: Any) -> Any:
    return app.test_client()


_CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def csrf_from(response: Any) -> str:
    match = _CSRF_RE.search(response.get_data(as_text=True))
    assert match, "page has no CSRF token"
    return match.group(1)


@pytest.fixture
def logged_in(client: Any) -> Any:
    token = csrf_from(client.get("/login"))
    resp = client.post("/login", data={"username": ADMIN_USER, "password": ADMIN_PASSWORD, "csrf_token": token})
    assert resp.status_code == 302
    return client


def csrf(client: Any) -> str:
    return csrf_from(client.get("/items"))


def png_bytes(size: tuple[int, int] = (40, 30), mode: str = "RGBA") -> io.BytesIO:
    from PIL import Image

    buf = io.BytesIO()
    Image.new(mode, size, (200, 30, 30, 255) if mode == "RGBA" else (200, 30, 30)).save(buf, format="PNG")
    buf.seek(0)
    return buf
