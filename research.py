"""Verified research queries and evidence displayed with CondoGPT answers."""

import json
import re
from dataclasses import dataclass, replace
from datetime import date
from typing import Annotated, Literal

import sqlparse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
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

_COVERAGE_SQL = "SELECT buildings, units, markets, sales, first_year, last_year FROM condo_public.coverage"

Year = Annotated[int, Field(strict=True, ge=1900, le=2100)]
Location = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class PublicResearchRequest(BaseModel):
    """Select a supported condo sales aggregate and filters, or mark a request unsupported."""

    model_config = ConfigDict(extra="forbid")

    metric: Literal["sales_count", "median_sale_price", "average_sale_price", "unsupported"]
    group_by: Literal["overall", "year", "building"] = "overall"
    start_year: Year | None = None
    end_year: Year | None = None
    building: Location | None = None
    street: Location | None = None
    chart: bool = False

    @model_validator(mode="after")
    def check_year_range(self):
        if self.start_year and self.end_year and self.start_year > self.end_year:
            raise ValueError("Start year must precede or equal end year")
        return self


_METRICS = {
    "sales_count": ('COUNT(*)', 'Sale count'),
    "median_sale_price": ('ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY s.sale_price))::numeric, 2)',
                          'Median sale price (USD)'),
    "average_sale_price": ('ROUND(AVG(s.sale_price), 2)', 'Average sale price (USD)'),
}


def public_research(db, request: PublicResearchRequest) -> tuple[str, QueryEvidence]:
    metric_sql, metric_label = _METRICS[request.metric]
    select = f'{metric_sql} AS "{metric_label}"'
    filters = ["Approved buildings only", "Flagged units and sales excluded", "Miami-Dade market excluded"]
    conditions = []
    parameters = {}
    if request.metric != "sales_count":
        conditions.append("s.sale_price IS NOT NULL")
    if request.start_year is not None:
        conditions.append("s.closing_date >= :start_date")
        parameters["start_date"] = date(request.start_year, 1, 1)
        filters.append(f"Closing year from {request.start_year}")
    if request.end_year is not None:
        conditions.append("s.closing_date < :end_date")
        parameters["end_date"] = date(request.end_year + 1, 1, 1)
        filters.append(f"Closing year through {request.end_year}")
    if request.building:
        conditions.append("(STRPOS(LOWER(s.building_name), LOWER(:building)) > 0 OR STRPOS(LOWER(s.address), LOWER(:building)) > 0)")
        parameters["building"] = request.building
        filters.append(f"Building name or address contains {request.building}")
    if request.street:
        if request.street.casefold().rstrip(".") in {"collins", "collins ave", "collins avenue"}:
            conditions.append(r"s.address ~* '\mCollins\s+(Avenue|Ave)\M'")
            filters.append("Collins Avenue or Collins Ave in the building address")
        else:
            conditions.append("STRPOS(LOWER(s.address), LOWER(:street)) > 0")
            parameters["street"] = request.street
            filters.append(f"Building address contains {request.street}")

    suffix = ""
    if request.group_by == "year":
        select = 'EXTRACT(YEAR FROM s.closing_date)::integer AS "Year", ' + select
        conditions.append("s.closing_date IS NOT NULL")
        suffix = '\nGROUP BY 1 ORDER BY 1 DESC LIMIT 100'
        filters.append("Up to 100 most recent years with qualifying sales")
    elif request.group_by == "building":
        select = 's.building_name AS "Building", s.address AS "Address", ' + select
        suffix = f'\nGROUP BY s.building_id, s.building_name, s.address ORDER BY "{metric_label}" DESC, "Building", "Address" LIMIT 10'
        filters.append("Top 10 buildings by the selected metric")
    elif request.metric != "sales_count":
        suffix = "\nHAVING COUNT(*) > 0"

    where = "\nWHERE " + "\n  AND ".join(conditions) if conditions else ""
    sql = f"SELECT {select}\nFROM condo_public.eligible_sales AS s{where}{suffix}"
    output, validation = safe_run(db, sql, parameters=parameters)
    evidence = query_evidence(validation.sql or sql, output)
    if evidence.row_count is None:
        raise ResearchQueryError("The sales lookup could not complete. Try again in a moment.")
    return output, replace(evidence, filters=tuple(filters), has_table=True)


def collins_ranking_year(question: str) -> int | None:
    match = _COLLINS_RANKING.fullmatch(" ".join(question.split()))
    return int(match["year"]) if match else None


def collins_ranking(db, year: int) -> tuple[str, QueryEvidence]:
    sql = r"""
SELECT building_name AS "Building", address AS "Address", COUNT(*) AS "Sales"
FROM condo_public.eligible_sales
WHERE address ~* '\mCollins\s+(Avenue|Ave)\M'
  AND closing_date >= :start_date
  AND closing_date < :end_date
GROUP BY building_id, building_name, address
ORDER BY "Sales" DESC, "Building", "Address"
LIMIT 5
""".strip()
    output, validation = safe_run(db, sql, parameters={"start_date": date(year, 1, 1), "end_date": date(year + 1, 1, 1)})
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
