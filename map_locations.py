"""Match answer rows to building coordinates in the repository's condo snapshot."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class BuildingMarker:
    name: str
    address: str
    latitude: float
    longitude: float
    sales: int | None


@dataclass(frozen=True)
class BuildingMap:
    markers: tuple[BuildingMarker, ...]
    unmapped: int


def _key(value) -> str:
    key = re.sub(r"[^\w]+", " ", str(value or "").casefold()).strip()
    return re.sub(r"\bavenue\b", "ave", key)


@lru_cache(maxsize=1)
def _catalog():
    rows = json.loads(Path(__file__).with_name("building_locations.json").read_text(encoding="utf-8"))
    names, addresses = defaultdict(list), defaultdict(list)
    for name, address, lat, lon in rows:
        location = (name, address, lat, lon)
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
    for row in rows:
        if not isinstance(row, list) or len(row) != len(columns):
            continue
        address = _key(row[address_index]) if address_index is not None else ""
        name = _key(row[name_index]) if name_index is not None else ""
        if not (address or name):
            continue
        candidates = addresses.get(address, []) if address else names.get(name, [])
        if len(candidates) > 1 and name:
            candidates = [candidate for candidate in candidates if _key(candidate[0]) == name]
        if len(candidates) != 1:
            unmapped.add((address, name))
            continue
        title, location, lat, lon = candidates[0]
        sales_text = str(row[sales_index]) if sales_index is not None else ""
        sales = int(sales_text) if sales_text.isascii() and sales_text.isdecimal() and len(sales_text) <= 12 else None
        if location in matches:
            sales = None  # Multiple rows for one building can represent different groups.
        matches[location] = BuildingMarker(title or location, location, lat, lon, sales)

    return BuildingMap(tuple(matches.values()), len(unmapped)) if matches or unmapped else None
