import unittest
from unittest.mock import patch

from research import collins_ranking, collins_ranking_year, query_evidence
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
        self.assertIn("b.address ~*", query.call_args.args[1])
        self.assertEqual(details.row_count, 1)
        self.assertIn("Closing dates in 2023", details.filters)
