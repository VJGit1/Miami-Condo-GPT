"""Unit tests for tool definitions, schemas, and SafeSQLQueryTool."""

import json
import os
import unittest
from unittest.mock import patch

from tools import (
    GeocodingTool,
    GeocodingInput,
    DirectionsTool,
    DirectionsInput,
    PlacesTool,
    PlacesInput,
    ShowMapTool,
    ShowChartTool,
    SafeSQLQueryTool,
    SQLQueryInput,
    query_as_list,
)


class TestTools(unittest.TestCase):

    def test_geocoding_tool_schema(self):
        tool = GeocodingTool()
        self.assertEqual(tool.args_schema, GeocodingInput)
        valid = GeocodingInput(address="1000 Ocean Dr, Miami Beach, FL")
        self.assertEqual(valid.address, "1000 Ocean Dr, Miami Beach, FL")

        with self.assertRaises(Exception):
            GeocodingInput()  # missing address

    def test_directions_tool_schema(self):
        tool = DirectionsTool()
        self.assertEqual(tool.args_schema, DirectionsInput)
        valid = DirectionsInput(origin="1000 Collins Ave", destination="South Pointe Elementary")
        self.assertEqual(valid.origin, "1000 Collins Ave")
        self.assertEqual(valid.destination, "South Pointe Elementary")

        with self.assertRaises(Exception):
            DirectionsInput(origin="1000 Collins Ave")  # missing destination

    def test_safe_sql_tool_schema(self):
        tool = SafeSQLQueryTool()
        self.assertEqual(tool.args_schema, SQLQueryInput)
        valid = SQLQueryInput(query="SELECT * FROM core_condobuilding")
        self.assertEqual(valid.query, "SELECT * FROM core_condobuilding")

    def test_safe_sql_tool_blocks_destructive_query(self):
        class MockDB:
            def run(self, q):
                return "ok"

        tool = SafeSQLQueryTool(db=MockDB())
        result = tool.run({"query": "DROP TABLE core_condosale"})
        self.assertIn("Query blocked by SQL gateway", result)

    def test_places_tool_accepts_location_radius_and_type(self):
        tool = PlacesTool()
        self.assertEqual(tool.name, "google_places")
        self.assertEqual(tool.args_schema, PlacesInput)
        valid = PlacesInput(query="elementary school", location="25.76,-80.19", radius=5000, type="school")
        self.assertEqual(valid.location, "25.76,-80.19")
        self.assertEqual(valid.type, "school")

    def test_places_tool_missing_key_returns_error(self):
        with patch.dict(os.environ, {"GPLACES_API_KEY": ""}):
            result = PlacesTool()._run("elementary school")
        self.assertIn("GPLACES_API_KEY", result)

    def test_show_map_returns_marker_div(self):
        class FailingGeocoder:
            def geocode(self, address):
                raise RuntimeError("offline")

        html = ShowMapTool(gmaps_client=FailingGeocoder())._run(
            markers=[
                {
                    "name": "Sample Building",
                    "address": "1 Example Street",
                    "lat": 25.76,
                    "lon": -80.13,
                }
            ]
        )
        self.assertIn('id="map"', html)
        self.assertIn("data-markers=", html)
        self.assertIn("25.76", html)
        self.assertNotIn("<script", html.lower())
        self.assertNotIn("LATITUDE_NUMBER", html)
        self.assertNotIn("initMap", html)

    def test_show_map_uses_geocoded_address(self):
        class FakeGeocoder:
            def geocode(self, address):
                return [{"geometry": {"location": {"lat": 1.25, "lng": 2.5}}}]

        html = ShowMapTool(gmaps_client=FakeGeocoder())._run(
            markers=[{"name": "Sample", "address": "1 Example Street", "lat": 9.0, "lon": 8.0}]
        )
        self.assertIn("1.25", html)
        self.assertIn("2.5", html)
        self.assertNotIn("9.0", html)

    def test_places_limit_is_capped_at_five(self):
        tool = PlacesTool()
        with patch.dict(os.environ, {"GPLACES_API_KEY": "test-key"}), patch("tools.requests.post") as post:
            post.return_value.json.return_value = {
                "places": [
                    {
                        "displayName": {"text": f"Place {index}"},
                        "formattedAddress": f"{index} Example Street",
                        "location": {"latitude": float(index), "longitude": float(-index)},
                    }
                    for index in range(1, 8)
                ]
            }
            limited = tool._run(query="school", limit=3).splitlines()
            capped = tool._run(query="school", limit=99).splitlines()
        self.assertEqual(len(limited), 3)
        self.assertIn("lon:", limited[0])
        self.assertEqual(len(capped), 5)

    def test_nearby_places_follow_distance_order_and_cap(self):
        tool = PlacesTool()
        with patch.dict(os.environ, {"GPLACES_API_KEY": "test-key"}), patch("tools.requests.post") as post:
            post.return_value.json.return_value = {
                "places": [
                    {
                        "displayName": {"text": f"Place {index}"},
                        "formattedAddress": f"{index} Example Street",
                        "location": {"latitude": float(index) / 100, "longitude": 0.0},
                    }
                    for index in (4, 1, 6, 2, 7, 3, 5)
                ]
            }
            limited = tool._run(query="school", location="0,0", type="school", limit=2).splitlines()
            body = post.call_args.kwargs["json"]
            self.assertEqual(body.get("rankPreference"), "DISTANCE")
            self.assertEqual(body.get("includedType"), "school")
            self.assertIn("places:searchText", post.call_args.args[0])
            capped = tool._run(query="school", location="0,0", type="school", limit=99).splitlines()
            radius_limited = tool._run(query="library", location="0,0", radius=1200).splitlines()
            self.assertNotIn("includedType", post.call_args.kwargs["json"])
            self.assertEqual(post.call_args.kwargs["json"]["locationBias"]["circle"]["radius"], 1200)
        self.assertEqual(len(limited), 2)
        self.assertTrue(limited[0].startswith("Place 1 |"))
        self.assertTrue(limited[1].startswith("Place 2 |"))
        self.assertIn("lat:", limited[0])
        self.assertIn("lon:", limited[0])
        self.assertEqual(len(capped), 5)
        self.assertTrue(capped[0].startswith("Place 1 |"))
        self.assertEqual(len(radius_limited), 1)
        self.assertTrue(radius_limited[0].startswith("Place 1 |"))

    def test_render_places_is_one_line_each_without_address_label(self):
        from main import render_places

        tool_text = "\n".join(
            [
                "Place One | 10 Example Street | 100 m | lat: 1.0, lon: 2.0",
                "Place Two | 20 Example Street | 200 m | lat: 3.0, lon: 4.0",
            ]
        )
        html = str(render_places(tool_text))
        lines = [line.strip() for line in html.split("<br>") if line.strip()]
        self.assertEqual(
            lines,
            ["Place One, 10 Example Street, 100 m", "Place Two, 20 Example Street, 200 m"],
        )
        self.assertNotIn("Address:", html)
        self.assertNotIn("lat:", html)
        self.assertNotIn("lon:", html)

    def test_render_top_n_sql_rows_with_headers(self):
        from main import render_sql_rows

        sql = "SELECT label, amount FROM sample_sales ORDER BY amount DESC LIMIT 2"
        tool_text = "[('First', 30), ('Second', 10)]"
        html = str(render_sql_rows(tool_text, sql))
        self.assertIn("<th>label</th>", html)
        self.assertIn("<th>amount</th>", html)
        self.assertIn("<td>First</td>", html)
        self.assertIn("<td>Second</td>", html)
        self.assertEqual(html.count("<tr>"), 3)

    def test_ranked_sql_uses_its_own_result_and_preserves_summary(self):
        from langchain_core.messages import AIMessage, ToolMessage
        from main import process_question

        ranked_sql = "SELECT label FROM sample_sales ORDER\nBY amount DESC LIMIT /* top row */ 1"
        plain_sql = "SELECT label FROM other_sales"
        steps = [
            {"agent": {"messages": [AIMessage(content="", tool_calls=[
                {"name": "sql_db_query", "args": {"query": ranked_sql}, "id": "ranked"},
                {"name": "sql_db_query", "args": {"query": plain_sql}, "id": "plain"},
            ])]}},
            {"tools": {"messages": [
                ToolMessage(content=json.dumps({"columns": ["label"], "rows": [["Ocean | Tower"]]}),
                            name="sql_db_query", tool_call_id="ranked"),
                ToolMessage(content=json.dumps({"columns": ["label"], "rows": [["Other Tower"]]}),
                            name="sql_db_query", tool_call_id="plain"),
            ]}},
            {"agent": {"messages": [AIMessage(content="Ocean | Tower had the highest sales.")]}},
        ]
        with patch("main.agent_executor") as agent:
            agent.stream.return_value = iter(steps)
            table, summary = process_question("Find the top building", [])
        self.assertIn("<td>Ocean | Tower</td>", table)
        self.assertNotIn("Other Tower", table)
        self.assertIn("Ocean | Tower had the highest sales.", summary)

    def test_show_chart_returns_canvas_without_script(self):
        html = ShowChartTool()._run(labels=["A", "B"], values=[1, 2])
        self.assertIn("<canvas", html)
        self.assertIn("data-labels=", html)
        self.assertIn("data-values=", html)
        self.assertNotIn("<script", html.lower())

    def test_query_as_list_keeps_street_numbers(self):
        class MockDB:
            def run(self, query):
                return "[('1000 Collins Avenue',), ('1 Hotel',)]"

        values = query_as_list(MockDB(), "SELECT address FROM core_condobuilding")
        self.assertIn("1000 Collins Avenue", values)
        self.assertIn("1 Hotel", values)


if __name__ == "__main__":
    unittest.main()
