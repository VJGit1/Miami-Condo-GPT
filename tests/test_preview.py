import os
from decimal import Decimal
import unittest
from unittest.mock import Mock, patch

import main
import server
from research import MarketSnapshot, QueryEvidence
from tools import SafeSQLQueryTool, setup_tools


class TestPreview(unittest.TestCase):
    def test_preview_requires_hosted_url_and_tls(self):
        with patch.object(main, "PREVIEW_MODE", True), patch.dict(
            os.environ, {"DATABASE_URL": "", "PG_USER": "local_user", "PG_PASSWORD": "local_password"},
        ):
            self.assertIsNone(main.database_url())
            os.environ["DATABASE_URL"] = "postgresql://reader@db.example/condos"
            self.assertEqual(main.database_url().query["sslmode"], "require")

    def test_preview_turns_off_optional_tools_and_routes(self):
        with patch("tools._sql_tools", return_value=[SafeSQLQueryTool()]), patch("tools._proper_noun_tool") as embeddings:
            tools = setup_tools(None, None, preview=True)
            self.assertEqual([tool.name for tool in tools], ["sql_db_query", "show_chart"])
            embeddings.assert_not_called()

        with patch.object(server, "PREVIEW_MODE", True), patch.object(main, "PREVIEW_MODE", True):
            with server.app.test_client() as client:
                self.assertNotIn(b'id="voice-talk"', client.get("/").data)
                self.assertEqual(client.post("/voice/transcribe").status_code, 404)
                self.assertEqual(client.post("/voice/speak").status_code, 404)
                self.assertEqual(client.get("/downloads/" + "0" * 32 + ".pdf").status_code, 404)
            self.assertIn("PDF export is unavailable", main.execute_generated_pdf("print('hello')"))

    def test_health_distinguishes_missing_configuration_from_ready(self):
        with patch.dict(server.app.config, SECRET_KEY=None), patch("server.database_url", return_value=None), patch.dict(
            os.environ, {"OPENAI_API_KEY": ""},
        ):
            with server.app.test_client() as client:
                self.assertEqual(client.get("/").status_code, 200)
                self.assertEqual(client.get("/healthz").status_code, 503)

        db = Mock()
        with patch.dict(server.app.config, SECRET_KEY="test"), patch("server.database_url", return_value="db"), patch(
            "server.get_database", return_value=db,
        ), patch.dict(os.environ, {"OPENAI_API_KEY": "test"}):
            response = server.app.test_client().get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["checks"]["openai"], "configured")
        db.run.assert_called_once_with("SELECT 1")

    def test_market_breakdown_uses_the_dashboard_selection(self):
        market = {"id": 8, "name": "Miami Beach"}
        coverage = {
            "years": [2024, 2023], "market_options": [market],
            "sales": 5, "buildings": 2, "units": 3, "markets": 1, "first_year": 2023, "last_year": 2024,
        }
        snapshot = MarketSnapshot(5, 2, 4, Decimal("970000"), (1, 2, 1, 0, 0))
        details = QueryEvidence("SELECT 1", 1, ("Market: Miami Beach",))
        with patch.dict(server.app.config, SECRET_KEY="test"), patch(
            "server.overview", return_value=coverage,
        ), patch("server.load_market_snapshot", return_value=(snapshot, details)) as load:
            response = server.app.test_client().post("/?year=2023&market=8", data={"market_price": "1"})
        load.assert_called_once_with(2023, market)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"$970,000", response.data)
        self.assertIn(b"4 recorded sales", response.data)
        self.assertIn(b"1 sale was missing a price", response.data)
        self.assertIn(b"Sale price distribution", response.data)
