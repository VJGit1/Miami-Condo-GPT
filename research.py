"""Verified research queries and evidence displayed with CondoGPT answers."""

import json
import re
from dataclasses import dataclass, replace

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


_COLLINS_RANKING = re.compile(
    r"(?:which|what) (?:condo )?buildings on collins(?: ave(?:nue)?\.?)?"
    r" had the most (?:condo )?sales in (?P<year>(?:19|20)[0-9]{2})[?.]?",
    re.IGNORECASE,
)

_COVERAGE_SQL = """
SELECT
    (SELECT COUNT(*) FROM public.core_condobuilding) AS buildings,
    (SELECT COUNT(*) FROM public.core_condounit) AS units,
    (SELECT COUNT(*) FROM public.core_condomarket) AS markets,
    COUNT(*) AS sales,
    EXTRACT(YEAR FROM MIN(closing_date))::integer AS first_year,
    EXTRACT(YEAR FROM MAX(closing_date))::integer AS last_year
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
