"""Match answer rows to building coordinates in the repository's condo snapshot."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class BuildingMarker:
    id: int
    name: str
    address: str
    latitude: float
    longitude: float
    sales: int | None


@dataclass(frozen=True)
class BuildingMap:
    markers: tuple[BuildingMarker, ...]
    unmapped: int
    row_ids: tuple[int | None, ...] = ()
    label_column: int = 0


def _key(value) -> str:
    key = re.sub(r"[^\w]+", " ", str(value or "").casefold()).strip()
    return re.sub(r"\bavenue\b", "ave", key)


@lru_cache(maxsize=1)
def _catalog():
    rows = json.loads(Path(__file__).with_name("building_locations.json").read_text(encoding="utf-8"))
    names, addresses = defaultdict(list), defaultdict(list)
    for index, (name, address, lat, lon) in enumerate(rows):
        location = (index, name, address, lat, lon)
        if name:
            names[_key(name)].append(location)
        addresses[_key(address)].append(location)
    return names, addresses


def match_buildings(columns: list[str], rows: list[list]) -> BuildingMap | None:
    fields = {_key(column).replace("_", " "): index for index, column in enumerate(columns)}
    name_index = next((fields[key] for key in ("building", "building name", "condo building", "condo building name", "alt name") if key in fields), None)
    address_index = next((fields[key] for key in ("address", "building address", "street address") if key in fields), None)
    sales_index = next((fields[key] for key in ("sales", "sale count", "sales count", "number of sales") if key in fields), None)
    if not rows or (name_index is None and address_index is None):
        return None

    names, addresses = _catalog()
    matches = {}
    unmapped = set()
    row_ids = [None] * len(rows)
    for index, row in enumerate(rows):
        if not isinstance(row, list) or len(row) != len(columns):
            continue
        address = _key(row[address_index]) if address_index is not None else ""
        name = _key(row[name_index]) if name_index is not None else ""
        if not (address or name):
            continue
        candidates = addresses.get(address, []) if address else names.get(name, [])
        if len(candidates) > 1 and name:
            candidates = [candidate for candidate in candidates if _key(candidate[1]) == name]
        if len(candidates) != 1:
            unmapped.add((address, name))
            continue
        marker_id, title, location, lat, lon = candidates[0]
        row_ids[index] = marker_id
        sales_text = str(row[sales_index]) if sales_index is not None else ""
        sales = int(sales_text) if sales_text.isascii() and sales_text.isdecimal() and len(sales_text) <= 12 else None
        if marker_id in matches:
            sales = None  # Multiple rows for one building can represent different groups.
        matches[marker_id] = BuildingMarker(marker_id, title or location, location, lat, lon, sales)

    if matches or unmapped:
        label_column = name_index if name_index is not None else address_index
        return BuildingMap(tuple(matches.values()), len(unmapped), tuple(row_ids), label_column or 0)
    return None


def answer_building_map(evidence) -> BuildingMap | None:
    tables = [query.building_map for query in evidence if query.building_map and query.has_table]
    if not tables:
        return next((query.building_map for query in reversed(evidence) if query.building_map), None)
    markers = {}
    for table in tables:
        for marker in table.markers:
            previous = markers.get(marker.id)
            if previous and previous.sales != marker.sales:
                marker = replace(marker, sales=None)
            markers[marker.id] = marker
    unmapped = sum(table.unmapped for table in tables)
    return BuildingMap(tuple(markers.values()), unmapped)
