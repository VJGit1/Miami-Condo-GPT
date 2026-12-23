"""Unit tests for PDF reports and model HTML extraction."""

import os
import re
import unittest

from main import GENERATED_DIR, extract_and_remove_html, process_markdown
from tools import CreatePdfReportTool, PdfReportInput


class TestPdfReport(unittest.TestCase):

    def _download_path(self, message: str) -> str:
        match = re.search(r'href="/downloads/([0-9a-f]{32}\.pdf)"', message)
        self.assertIsNotNone(match, message)
        path = os.path.join(GENERATED_DIR, match.group(1))
        self.addCleanup(lambda: os.path.isfile(path) and os.remove(path))
        return path

    def test_report_tool_writes_unique_pdf_from_data(self):
        message = CreatePdfReportTool().invoke({
            "title": "Collins Avenue sales",
            "paragraphs": ["The Carillon North Tower led with 11 sales."],
            "columns": ["Building", "Sales"],
            "rows": [["The Carillon North Tower", 11], ["Roney Palace", 8]],
        })
        path = self._download_path(message)
        with open(path, "rb") as pdf:
            self.assertEqual(pdf.read(5), b"%PDF-")

    def test_report_text_is_rendered_as_text_not_markup_or_code(self):
        message = CreatePdfReportTool().invoke({
            "title": "<b>__import__('os').system('whoami')</b>",
            "paragraphs": ["<script>alert(1)</script> & <font size=90>big</font>"],
        })
        self.assertTrue(os.path.isfile(self._download_path(message)))

    def test_report_input_is_bounded(self):
        with self.assertRaises(ValueError):
            PdfReportInput(title="x" * 121)
        with self.assertRaises(ValueError):
            PdfReportInput(title="Report", rows=[["row"]] * 201)


class TestModelHtml(unittest.TestCase):

    def test_python_blocks_are_left_as_text(self):
        text = "Here is the report:\n```python\nprint('hello')\n```"
        html_block, stripped_text = extract_and_remove_html(text)
        self.assertIsNone(html_block)
        self.assertEqual(stripped_text, text)

    def test_extract_html_chart_block(self):
        text = "Here is the chart:\n```html\n<canvas id='myChart'></canvas>\n```"
        html_block, stripped_text = extract_and_remove_html(text)
        self.assertIsNotNone(html_block)
        self.assertIn("<canvas></canvas>", str(html_block))
        self.assertEqual(stripped_text, "Here is the chart:")

    def test_model_html_preserves_table_and_removes_page_styles(self):
        html = "<style>p { color: blue; }</style><table><tr><td>Sales</td></tr></table>"
        fenced, _ = extract_and_remove_html(f"```html\n{html}\n```")
        for rendered in (fenced, process_markdown(html)):
            self.assertIn("<td>Sales</td>", rendered)
            self.assertNotIn("<style>", rendered)


if __name__ == "__main__":
    unittest.main()
