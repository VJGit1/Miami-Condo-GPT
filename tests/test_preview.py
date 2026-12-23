import os
from decimal import Decimal
import unittest
from unittest.mock import Mock, patch

import main
import server
from research import PublicResearchRequest, QueryEvidence
from tools import setup_tools


class TestPreview(unittest.TestCase):
    def test_preview_requires_hosted_url_and_tls(self):
        with patch.object(main, "PREVIEW_MODE", True), patch.dict(
            os.environ, {"DATABASE_URL": "", "PG_USER": "local_user", "PG_PASSWORD": "local_password"},
        ):
            self.assertIsNone(main.database_url())
            os.environ["DATABASE_URL"] = "postgresql://reader@db.example/condos"
            self.assertEqual(main.database_url().query["sslmode"], "require")

    def test_preview_turns_off_optional_tools_and_routes(self):
        with patch("tools._sql_tools") as sql_tools, patch("tools._proper_noun_tool") as embeddings:
            tools = setup_tools(None, None, preview=True)
            self.assertEqual(tools, [])
            sql_tools.assert_not_called()
            embeddings.assert_not_called()

        with patch.object(server, "PREVIEW_MODE", True), patch.object(main, "PREVIEW_MODE", True):
            with server.app.test_client() as client:
                self.assertNotIn(b'id="voice-talk"', client.get("/").data)
                self.assertEqual(client.post("/voice/transcribe").status_code, 404)
                self.assertEqual(client.post("/voice/speak").status_code, 404)
                self.assertEqual(client.get("/downloads/" + "0" * 32 + ".pdf").status_code, 404)

    def test_public_post_runs_the_approved_lookup_without_a_sign_in(self):
        lookup = PublicResearchRequest(metric="sales_count", group_by="year", chart=True)
        output = '{"columns":["Year","Sale count"],"rows":[[2025,12]]}'
        details = QueryEvidence("SELECT COUNT(*)", 1, ("Approved buildings only",))
        with (
            patch.object(server, "PREVIEW_MODE", True),
            patch.dict(server.app.config, SECRET_KEY="test"),
            patch("server.classify_public_question", return_value=lookup),
            patch("server.database_url", return_value="db"),
            patch("server.get_database"),
            patch("server.public_research", return_value=(output, details)) as research,
            patch("server.get_agent_executor") as agent,
            patch("server.overview", return_value=None),
        ):
            response = server.app.test_client().post("/", data={"question": "Can you graph sales by year?"})
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="salesChart"', response.data)
        self.assertIn(b"Approved buildings only", response.data)
        self.assertIs(research.call_args.args[1], lookup)
        agent.assert_not_called()

    def test_public_unsupported_classification_never_runs_a_lookup(self):
        with (
            patch("server.classify_public_question", return_value=PublicResearchRequest(metric="unsupported")),
            patch("server.get_database") as database,
        ):
            result = server.run_public_research("An unsupported request", [], [])
        self.assertIn("Try asking for sale counts", result[0])
        database.assert_not_called()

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

