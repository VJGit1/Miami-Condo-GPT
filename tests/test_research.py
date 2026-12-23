import json
import unittest
from datetime import date
from unittest.mock import patch

from pydantic import ValidationError

from main import render_sql_rows
from research import PublicResearchRequest, collins_ranking, collins_ranking_year, public_research, query_evidence
from sql_gateway import ValidationResult


class ResearchTest(unittest.TestCase):
    def test_collins_question_matches_both_street_spellings(self):
        self.assertEqual(collins_ranking_year("What buildings on Collins had the most sales in 2023?"), 2023)
        self.assertEqual(collins_ranking_year("Which buildings on Collins Avenue had the most sales in 2024?"), 2024)
        self.assertIsNone(collins_ranking_year("Which buildings on Collins had the most sales in 2023 under $1M?"))

    def test_evidence_distinguishes_zero_rows_from_failed_query(self):
        sql = "SELECT id FROM core_condosale WHERE id = 'example'"
        empty = query_evidence(sql, '{"columns":["id"],"rows":[]}')
        self.assertEqual(empty.row_count, 0)
        self.assertEqual(empty.filters, ("WHERE id = 'example'",))
        self.assertIn("LIMIT", empty.sql)
        self.assertIsNone(query_evidence(sql, "SQL execution error").row_count)

    def test_verified_ranking_records_filters_and_row_count(self):
        rows = '{"columns":["Building","Sales"],"rows":[["Roney Palace",31]]}'
        with patch("research.safe_run", return_value=(rows, ValidationResult(ok=True, sql="SELECT 1"))) as query:
            _, details = collins_ranking(None, 2023)
        self.assertIn("address ~*", query.call_args.args[1])
        self.assertEqual(details.row_count, 1)
        self.assertIn("Closing dates in 2023", details.filters)

        self.assertEqual(details.building_map.markers[0].name, "Roney Palace")
        self.assertEqual(details.building_map.markers[0].sales, 31)

    def test_map_uses_verified_addresses_and_counts_unmapped_buildings(self):
        sql = "SELECT id FROM core_condobuilding"
        rows = '''{"columns":["Building","Address","Sales"],"rows":[
            ["Roney Palace","2301 Collins Avenue",31],
            ["Roney Palace","123 Imaginary Ave",12],
            ["Roney Palace","123 Imaginary Ave",12]
        ]}'''
        evidence = query_evidence(sql, rows)
        self.assertEqual(evidence.row_count, 3)
        self.assertEqual(evidence.building_map.unmapped, 1)
        self.assertEqual(len(evidence.building_map.markers), 1)
        marker = evidence.building_map.markers[0]
        self.assertEqual(marker.sales, 31)
        self.assertEqual(evidence.building_map.row_ids, (marker.id, None, None))
        self.assertTrue(25 < marker.latitude < 26 and -81 < marker.longitude < -80)

    def test_aggregate_result_has_no_map(self):
        evidence = query_evidence("SELECT COUNT(*) FROM core_condosale", '{"columns":["Sales"],"rows":[[31698]]}')
        self.assertIsNone(evidence.building_map)

    def test_map_links_ranked_rows_by_verified_location(self):
        rows = json.dumps({"columns": ["Sales", "Building", "Address"], "rows": [
            [31, "Roney Palace", "2301 Collins Avenue"],
            [14, "Unknown", "123 Imaginary Ave"],
        ]})
        details = query_evidence("SELECT id FROM core_condobuilding", rows)
        (marker,) = details.building_map.markers
        rendered = str(render_sql_rows(rows, building_map=details.building_map))
        self.assertEqual(rendered.count("data-map-id"), 1)
        self.assertIn(f'<tr data-map-id="{marker.id}"><td>31</td>', rendered)
        self.assertIn('class="table-map-button" hidden>Roney Palace</button>', rendered)
        self.assertIn("<tr><td>14</td><td>Unknown</td>", rendered)

    def test_public_query_binds_filters_and_applies_record_visibility(self):
        lookup = PublicResearchRequest(metric="sales_count", building="Harbor Point", start_year=2023)
        with patch("research.safe_run", return_value=(
            '{"columns":["Sale count"],"rows":[[3]]}', ValidationResult(ok=True, sql=""),
        )) as run:
            public_research(None, lookup)
        sql = run.call_args.args[1]
        self.assertIn("FROM condo_public.eligible_sales", sql)
        self.assertIn(":building", sql)
        self.assertNotIn("Harbor Point", sql)
        self.assertEqual(run.call_args.kwargs["parameters"], {"building": "Harbor Point", "start_date": date(2023, 1, 1)})

    def test_public_building_ranking_carries_map_locations(self):
        lookup = PublicResearchRequest(metric="sales_count", group_by="building", street="Collins Avenue")
        rows = '{"columns":["Building","Address","Sale count"],"rows":[["Roney Palace","2301 Collins Avenue",31]]}'
        with patch("research.safe_run", return_value=(rows, ValidationResult(ok=True, sql=""))):
            _, details = public_research(None, lookup)
        self.assertTrue(details.has_table)
        self.assertEqual(details.building_map.markers[0].name, "Roney Palace")
        self.assertIn("Collins Avenue or Collins Ave in the building address", details.filters)

    def test_public_request_schema_rejects_unsanctioned_fields(self):
        with self.assertRaises(ValidationError):
            PublicResearchRequest.model_validate({"metric": "sales_count", "table": "core_condounit"})
