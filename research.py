"""Verified research queries and evidence displayed with CondoGPT answers."""

import json
import re
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation

import sqlparse
from sqlparse.sql import TokenList, Where

from map_locations import BuildingMap, match_buildings
from sql_gateway import safe_run, validate_sql


class ResearchQueryError(Exception):
    """A displayable research failure."""


@dataclass(frozen=True)
class QueryEvidence:
    sql: str
    row_count: int | None
    filters: tuple[str, ...]
    building_map: BuildingMap | None = None
    has_table: bool = False


_COLLINS_RANKING = re.compile(
    r"(?:which|what) (?:condo )?buildings on collins(?: ave(?:nue)?\.?)?"
    r" had the most (?:condo )?sales in (?P<year>(?:19|20)[0-9]{2})[?.]?",
    re.IGNORECASE,
)

_MEDIAN_PRICE = re.compile(
    r"(?:what (?:was|is) (?:the )?)?median (?:condo )?sale price in (?P<year>(?:19|20)[0-9]{2})[?.]?",
    re.IGNORECASE,
)

# Fixed price bands make distributions comparable across years and markets.
_PRICE_EDGES = (500_000, 1_000_000, 2_000_000, 5_000_000)
_PRICE_LABELS = ("Under $500k", "$500k to <$1M", "$1M to <$2M", "$2M to <$5M", "$5M and up")


@dataclass(frozen=True)
class MarketSnapshot:
    sales: int
    buildings: int
    priced_sales: int
    median: Decimal | None
    bands: tuple[int, ...]

    @property
    def median_label(self) -> str | None:
        if self.median is None:
            return None
        cents = self.median.quantize(Decimal("0.01"))
        return f"${cents:,.0f}" if cents == cents.to_integral_value() else f"${cents:,.2f}"

    @property
    def chart(self) -> list[dict]:
        peak = max(self.bands, default=0) or 1
        median_band = sum(self.median >= edge for edge in _PRICE_EDGES) if self.median is not None else -1
        return [
            {"label": label, "sales": count, "width": round(100 * count / peak, 2), "median": i == median_band}
            for i, (label, count) in enumerate(zip(_PRICE_LABELS, self.bands, strict=True))
        ]


def median_price_year(question: str) -> int | None:
    match = _MEDIAN_PRICE.fullmatch(" ".join(question.split()))
    return int(match["year"]) if match else None


def market_snapshot(
    db, year: int | None, market_id: int | None, market_name: str | None = None,
) -> tuple[MarketSnapshot, QueryEvidence]:
    conditions = ["b.approved", "NOT u.blacklist", "NOT s.blacklist", "s.closing_date IS NOT NULL"]
    filters = ["Approved buildings only", "Flagged units and sales excluded", "Median and chart use sales with prices"]
    if year is not None:
        conditions.append(f"s.closing_date >= DATE '{year:04d}-01-01' AND s.closing_date < DATE '{year + 1:04d}-01-01'")
        filters.insert(0, f"Closing dates in {year}")
    if market_id is not None:
        conditions.append(f"b.market_id = {market_id:d}")
        filters.insert(0, f"Market: {market_name}")

    bands = []
    for i in range(len(_PRICE_EDGES) + 1):
        limits = []
        if i > 0:
            limits.append(f"s.sale_price >= {_PRICE_EDGES[i - 1]}")
        if i < len(_PRICE_EDGES):
            limits.append(f"s.sale_price < {_PRICE_EDGES[i]}")
        bands.append(f"COUNT(*) FILTER (WHERE {' AND '.join(limits)}) AS band_{i}")

    sql = f"""
SELECT COUNT(*) AS sales, COUNT(DISTINCT b.id) AS buildings,
       COUNT(s.sale_price) AS priced_sales,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY s.sale_price) AS median,
       {', '.join(bands)}
FROM public.core_condosale AS s
JOIN public.core_condounit AS u ON s.condo_unit_id = u.id
JOIN public.core_condobuilding AS b ON u.building_id = b.id
WHERE {' AND '.join(conditions)}
""".strip()
    output, validation = safe_run(db, sql)
    try:
        payload = json.loads(output)
        row = dict(zip(payload["columns"], payload["rows"][0], strict=True))
        snapshot = MarketSnapshot(
            sales=row["sales"], buildings=row["buildings"], priced_sales=row["priced_sales"],
            median=Decimal(str(row["median"])) if row["median"] is not None else None,
            bands=tuple(row[f"band_{i}"] for i in range(len(_PRICE_EDGES) + 1)),
        )
    except (ValueError, TypeError, KeyError, IndexError, InvalidOperation) as exc:
        raise ResearchQueryError("The price analysis is temporarily unavailable.") from exc
    return snapshot, QueryEvidence(validation.sql or sql, 1, tuple(filters))


_COVERAGE_SQL = """
SELECT
    (SELECT COUNT(*) FROM public.core_condobuilding) AS buildings,
    (SELECT COUNT(*) FROM public.core_condounit) AS units,
    (SELECT COUNT(*) FROM public.core_condomarket) AS markets,
    COUNT(*) AS sales,
    EXTRACT(YEAR FROM MIN(closing_date))::integer AS first_year,
    EXTRACT(YEAR FROM MAX(closing_date))::integer AS last_year,
    ARRAY(
        SELECT DISTINCT EXTRACT(YEAR FROM s.closing_date)::integer AS sale_year
        FROM public.core_condosale AS s WHERE s.closing_date IS NOT NULL ORDER BY sale_year DESC
    ) AS years,
    (
        SELECT COALESCE(json_agg(json_build_object('id', id, 'name', name) ORDER BY name, id), '[]'::json)
        FROM public.core_condomarket
    ) AS market_options
FROM public.core_condosale
"""


def collins_ranking_year(question: str) -> int | None:
    match = _COLLINS_RANKING.fullmatch(" ".join(question.split()))
    return int(match["year"]) if match else None


def collins_ranking(db, year: int) -> tuple[str, QueryEvidence]:
    sql = rf"""
SELECT COALESCE(NULLIF(b.alt_name, ''), b.address) AS "Building",
       b.address AS "Address", COUNT(*) AS "Sales"
FROM public.core_condosale AS s
JOIN public.core_condounit AS u ON u.id = s.condo_unit_id
JOIN public.core_condobuilding AS b ON b.id = u.building_id
LEFT JOIN public.core_condomarket AS m ON m.id = b.market_id
WHERE b.address ~* '\mCollins\s+(Avenue|Ave)\M'
  AND s.closing_date >= DATE '{year:04d}-01-01'
  AND s.closing_date < DATE '{year + 1:04d}-01-01'
  AND b.approved AND NOT u.blacklist AND NOT s.blacklist
  AND m.name IS DISTINCT FROM 'Miami-Dade'
GROUP BY b.id, b.alt_name, b.address
ORDER BY "Sales" DESC, "Building", "Address"
LIMIT 5
""".strip()
    output, validation = safe_run(db, sql)
    evidence = query_evidence(validation.sql or sql, output)
    if evidence.row_count is None:
        raise ResearchQueryError("The Collins Avenue query failed. Try the question again.")
    return output, replace(
        evidence,
        has_table=True,
        filters=(f"Closing dates in {year}", "Collins Avenue or Collins Ave in the building address",
         "Approved buildings only", "Flagged units and sales excluded",
         "Miami-Dade market excluded", "Top 5 buildings by sale count"),
    )


def database_coverage(db) -> dict:
    output, _ = safe_run(db, _COVERAGE_SQL)
    try:
        payload = json.loads(output)
        return dict(zip(payload["columns"], payload["rows"][0], strict=True))
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise ResearchQueryError("Database coverage is unavailable.") from exc


def _filters(token_list: TokenList):
    for token in token_list.tokens:
        if isinstance(token, Where):
            yield " ".join(str(token).split())
        if isinstance(token, TokenList):
            yield from _filters(token)


def query_evidence(sql: str, tool_output: str) -> QueryEvidence:
    validation = validate_sql(sql)
    actual_sql = validation.sql if validation.ok else sql
    building_map = None
    try:
        payload = json.loads(tool_output)
        rows = payload.get("rows") if isinstance(payload, dict) else None
        count = len(rows) if isinstance(rows, list) else None
        columns = payload.get("columns") if isinstance(payload, dict) else None
        if isinstance(columns, list) and isinstance(rows, list):
            building_map = match_buildings(columns, rows)
    except ValueError:
        count = None
    filters = tuple(clause for statement in sqlparse.parse(actual_sql) for clause in _filters(statement))
    return QueryEvidence(actual_sql, count, filters, building_map)
