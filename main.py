import ast
import json
import logging
import os
import re
from functools import lru_cache
from threading import Lock
from uuid import uuid4
from dotenv import load_dotenv

load_dotenv()

import markdown
import nh3
import sqlparse
from dataclasses import replace
from map_locations import BuildingMap
from markupsafe import Markup, escape

from langchain_community.utilities.sql_database import SQLDatabase
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.pool import NullPool

# ReportLab imports available in execution scope for dynamically generated code
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from research import QueryEvidence, ResearchQueryError, query_evidence
from tools import setup_tools

logger = logging.getLogger(__name__)
PREVIEW_MODE = os.getenv("CONDO_PREVIEW") == "1" or os.getenv("VERCEL") == "1"
GENERATED_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "generated")
DEMO_TABLES = ["core_condobuilding", "core_condomarket", "core_condosale", "core_condounit"]
PREVIEW_PROMPT = """You are a condo analytics assistant for the data in a protected Miami Beach preview.
Use sql_db_schema when you need column names, and sql_db_query to answer questions about the data.
Sales link to units via condo_unit_id, units link to buildings via building_id, and buildings link
to markets via market_id. Use approved buildings and exclude blacklisted units and sales.
Street names are in core_condobuilding.address, not the building name. For Collins Avenue,
match both Collins Avenue and Collins Ave case insensitively. Use closing_date to filter years.
You already know these join columns. Query directly when possible and use schema lookup only
for unknown columns. When rows answer the question, respond instead of issuing another query.
Distinguish a successful result with zero rows from a blocked or failed query.
For top or bottom N questions, use ORDER BY and LIMIT. The app displays ordered result rows.
For a chart, query the data and call show_chart with matching labels and numeric values.
Use the saved conversation to interpret follow-up requests. Describe data gaps and never invent figures.
For building results, alias the building name as Building and include its street Address so the app can map it.
This preview supports text, tables, charts, and maps for matched buildings. PDF export and voice are unavailable.
"""

agent_lock = Lock()
agent_executor = None


def database_url() -> URL | None:
    if configured_url := os.getenv("DATABASE_URL"):
        url = make_url(configured_url)
        if url.drivername == "postgres":
            url = url.set(drivername="postgresql")
        if PREVIEW_MODE and url.query.get("sslmode") not in {"require", "verify-ca", "verify-full"}:
            url = url.update_query_dict({"sslmode": "require"})
        return url
    user, password = os.getenv("PG_USER"), os.getenv("PG_PASSWORD")
    if PREVIEW_MODE or not user or not password:
        return None
    return URL.create(
        "postgresql",
        username=user,
        password=password,
        host=os.getenv("PG_HOST", "localhost"),
        port=int(os.getenv("PG_PORT", "5432")),
        database=os.getenv("PG_DB", "condo_gpt"),
    )


@lru_cache(maxsize=1)
def get_database(url: URL) -> SQLDatabase:
    engine_options = {"poolclass": NullPool} if PREVIEW_MODE else {"pool_pre_ping": True}
    engine = create_engine(url, connect_args={"connect_timeout": 5}, **engine_options)
    try:
        if PREVIEW_MODE:
            return SQLDatabase(engine, include_tables=DEMO_TABLES, sample_rows_in_table_info=0, lazy_table_reflection=True)
        return SQLDatabase(engine)
    except Exception:
        engine.dispose()
        raise


def system_prompt(db: SQLDatabase) -> str:
    if PREVIEW_MODE:
        return PREVIEW_PROMPT
    from boilerplate import (
        building_marker_format_boilerplate,
        holding_period_boilerplate,
        javascript_map_boilerplate,
        marker_boilerplate,
        school_marker_format_boilerplate,
        two_bed_holding_period_boilerplate,
    )
    from prefix import SQL_PREFIX

    return SQL_PREFIX.format(
        table_names=db.get_usable_table_names(),
        marker_boilerplate=marker_boilerplate,
        holding_period_boilerplate=holding_period_boilerplate,
        two_bed_holding_period_boilerplate=two_bed_holding_period_boilerplate,
        javascript_map_boilerplate=javascript_map_boilerplate,
        building_marker_format_boilerplate=building_marker_format_boilerplate,
        school_marker_format_boilerplate=school_marker_format_boilerplate,
    )


def get_agent_executor():
    global agent_executor
    if agent_executor is not None or not os.getenv("OPENAI_API_KEY"):
        return agent_executor
    with agent_lock:
        if agent_executor is None:
            try:
                if (url := database_url()) is None:
                    return None
                db = get_database(url)
                model_options = {"timeout": 12, "max_retries": 0} if PREVIEW_MODE else {}
                llm = ChatOpenAI(model="gpt-4o-mini", temperature=0.0, **model_options)
                agent_executor = create_react_agent(
                    llm, setup_tools(db, llm, preview=PREVIEW_MODE),
                    state_modifier=SystemMessage(content=system_prompt(db)),
                )
            except Exception as exc:
                logger.warning("Agent initialization failed (%s)", type(exc).__name__)
    return agent_executor


def log_sql_query(sql: str) -> None:
    if not PREVIEW_MODE:
        print(f"\n[SQL GATEWAY EXECUTE]\n{sql}\n")


def _iter_messages(update) -> list:
    if not isinstance(update, dict):
        return []
    messages = update.get("messages", [])
    if not messages:
        return []
    if not isinstance(messages, list):
        return [messages]
    return messages


def _tool_call_name(call) -> str:
    if isinstance(call, dict):
        return str(call.get("name") or "")
    return str(getattr(call, "name", "") or "")


def _tool_call_args(call) -> dict:
    if isinstance(call, dict):
        args = call.get("args", {})
    else:
        args = getattr(call, "args", {})
    return args if isinstance(args, dict) else {}


def _named_content(msg) -> tuple[str, str]:
    if isinstance(msg, dict):
        return str(msg.get("name") or ""), str(msg.get("content") or "")
    return str(getattr(msg, "name", "") or ""), str(getattr(msg, "content", "") or "")


_MAP_DIV = re.compile(
    r"<div\b[^>]*\bid=(['\"])map\1[^>]*>(?:[\s\S]*?</div>)?",
    re.IGNORECASE,
)
_MAP_SCRIPT = re.compile(r"<script\b[^>]*>[\s\S]*?</script>", re.IGNORECASE)


def _is_model_chart(text: str) -> bool:
    lowered = text.lower()
    return "new chart(" in lowered or "getcontext(" in lowered or "data-labels=" in lowered


def _without_model_chart(text: str) -> str:
    def drop_script(match: re.Match) -> str:
        block = match.group(0)
        if "new chart(" in block.lower() or "chart(" in block.lower():
            return ""
        return block

    cleaned = re.sub(r"<script\b[^>]*>[\s\S]*?</script>", drop_script, text, flags=re.IGNORECASE)
    cleaned = re.sub(r"<canvas\b[^>]*>[\s\S]*?</canvas>", "", cleaned, flags=re.IGNORECASE)
    if _is_model_chart(cleaned):
        return ""
    return cleaned.strip()


def _is_model_map(text: str) -> bool:
    lowered = text.lower()
    return 'id="map"' in lowered or "id='map'" in lowered or "initmap" in lowered


def _without_model_map(text: str) -> str:
    def drop_script(match: re.Match) -> str:
        block = match.group(0)
        if "initmap" in block.lower() or "google.maps" in block.lower():
            return ""
        return block

    cleaned = _MAP_SCRIPT.sub(drop_script, text)
    cleaned = _MAP_DIV.sub("", cleaned)
    return cleaned.strip()


_MODEL_HTML = nh3.Cleaner(
    tags=nh3.ALLOWED_TAGS | {"canvas"},
    attributes={
        "a": {"href", "title"},
        "code": {"class"},
        "div": {"class"},
        "td": {"colspan", "rowspan"},
        "th": {"colspan", "rowspan"},
    },
    url_schemes={"http", "https", "mailto"},
)


def process_html(text: str) -> str:
    """Sanitize model HTML before putting it into the page."""
    return _MODEL_HTML.clean(text)


def detect_malicious_code(code: str) -> bool:
    """Scan generated Python code against dangerous system modules and methods."""
    malicious_patterns = [
        r'import\s+(sys|subprocess|shlex|socket|ctypes|signal|multiprocessing)',
        r'os\.(system|popen|remove|rmdir|rename|chmod|chown|kill|fork)',
        r'subprocess\.(Popen|run|call|check_output)',
        r'eval\(',
        r'compile\(',
        r'shutil\.(copy|move|rmtree)',
        r'socket\.',
        r'requests\.',
        r'urllib\.',
        r'getattr\(', r'setattr\(',
        r'globals\(', r'locals\(',
        r'importlib\.',
        r'input\(',
        r'os\.exec',
    ]

    for pattern in malicious_patterns:
        if re.search(pattern, code):
            print(f"[SECURITY ALERT] Potentially dangerous pattern detected: {pattern}")
            return True
    return False


def _restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
    """Allow generated reports to import ReportLab and nothing else."""
    if level != 0 or name.split(".", 1)[0] != "reportlab":
        raise ImportError(f"Import of {name} is not allowed")
    return __import__(name, globals, locals, fromlist, level)


def _pdf_namespace() -> dict:
    return {
        "__builtins__": {
            "__import__": _restricted_import,
            "abs": abs,
            "all": all,
            "any": any,
            "bool": bool,
            "dict": dict,
            "enumerate": enumerate,
            "float": float,
            "int": int,
            "len": len,
            "list": list,
            "max": max,
            "min": min,
            "print": print,
            "range": range,
            "round": round,
            "sorted": sorted,
            "str": str,
            "sum": sum,
            "tuple": tuple,
            "zip": zip,
        },
        "letter": letter,
        "canvas": canvas,
        "colors": colors,
        "getSampleStyleSheet": getSampleStyleSheet,
        "Paragraph": Paragraph,
        "SimpleDocTemplate": SimpleDocTemplate,
        "Spacer": Spacer,
        "Table": Table,
        "TableStyle": TableStyle,
    }


def _rewrite_pdf_target(code: str, pdf_path: str) -> str:
    """Point the first PDF filename in generated code at a unique file."""
    literal = pdf_path.replace("\\", "/")

    def _replace(match: re.Match) -> str:
        quote = match.group("q")
        return f"{quote}{literal}{quote}"

    rewritten, count = re.subn(
        r"""(?P<q>['"])(?P<name>[^'"]+\.pdf)(?P=q)""",
        _replace,
        code,
        count=1,
    )
    return rewritten if count else code


def execute_generated_pdf(code: str) -> Markup:
    if PREVIEW_MODE:
        return process_markdown("PDF export is unavailable in this preview.")
    """Run report code in an isolated namespace. Claim success only if the file exists."""
    if detect_malicious_code(code):
        return Markup(escape("PDF generation was blocked because the code failed the safety scan."))

    os.makedirs(GENERATED_DIR, exist_ok=True)
    filename = f"{uuid4().hex}.pdf"
    pdf_path = os.path.join(GENERATED_DIR, filename)
    namespace = _pdf_namespace()
    try:
        exec(_rewrite_pdf_target(code, pdf_path), namespace)
    except Exception as exc:
        print(f"[EXEC ERROR] Error executing generated code: {exc}")
        return Markup(escape(f"PDF generation failed: {exc}"))

    if os.path.isfile(pdf_path):
        return Markup(
            f'PDF generated. <a href="/downloads/{filename}">Download PDF</a>'
        )
    return Markup(escape("PDF generation failed: the script did not write a PDF file."))


def extract_and_remove_html(text: str) -> tuple[Markup | None, str, str | None]:
    """
    Extract dynamic Python code (for PDF report generation) and HTML blocks (for Chart.js / Maps).
    """
    # 1. Check for Python code blocks
    python_pattern = r'<pre\s+class="codehilite"><code\s+class="language-python">(.*?)</code></pre>'
    md_pattern = r"```python\s*([\s\S]*?)\s*```"
    python_match = re.search(python_pattern, text, re.DOTALL | re.IGNORECASE)
    md_match = re.search(md_pattern, text, re.DOTALL)
    code_match = python_match or md_match

    if code_match:
        code = code_match.group(1).strip()
        # Decode HTML entities if any
        code = (
            code.replace("&quot;", '"')
            .replace("&amp;", "&")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&#39;", "'")
        )
        if python_match:
            remaining = re.sub(python_pattern, "", text, count=1, flags=re.DOTALL | re.IGNORECASE)
        else:
            remaining = re.sub(md_pattern, "", text, count=1, flags=re.DOTALL)
        return None, remaining.strip(), code

    # 2. Check for HTML code blocks (Chart.js / Maps)
    html_pattern = r"```html\s*([\s\S]*?)\s*```"
    match = re.search(html_pattern, text, re.IGNORECASE)
    if match:
        html_code = match.group(1).strip()
        cleaned_html = process_html(html_code)
        text_without_html = re.sub(html_pattern, "", text, flags=re.IGNORECASE).strip()
        return Markup(cleaned_html), text_without_html, None

    return None, text, None


def process_markdown(text: str) -> Markup:
    """Convert Markdown to safe HTML with syntax highlighting."""
    html_content = markdown.markdown(text, extensions=["extra", "codehilite"])
    return Markup(process_html(html_content))


_PLACE_ROW_DISTANCE = re.compile(
    r"^(?P<name>[^|]+)\|\s*(?P<address>[^|]*)\|\s*(?P<distance>[^|]+)\|\s*lat:\s*[^,]+,\s*lon:\s*\S+\s*$"
)
_PLACE_ROW = re.compile(
    r"^(?P<name>[^|]+)\|\s*(?P<address>[^|]*)\|\s*lat:\s*[^,]+,\s*lon:\s*\S+\s*$"
)


def parse_place_rows(tool_text: str) -> list[tuple[str, str, str]]:
    """Read google_places rows. Each row is name, address, and optional distance."""
    rows = []
    for raw in (tool_text or "").splitlines():
        line = raw.strip()
        match = _PLACE_ROW_DISTANCE.match(line) or _PLACE_ROW.match(line)
        if not match:
            continue
        name = match.group("name").strip()
        address = match.group("address").strip()
        distance = (match.groupdict().get("distance") or "").strip()
        if name:
            rows.append((name, address, distance))
    return rows


def render_places(tool_text: str) -> Markup | None:
    """One visible line per place: name, address, and distance. No coordinates."""
    rows = parse_place_rows(tool_text)
    if not rows:
        return None
    lines = []
    for name, address, distance in rows:
        parts = [name]
        if address:
            parts.append(address)
        if distance:
            parts.append(distance)
        lines.append(str(escape(", ".join(parts))))
    return Markup("<br>\n".join(lines))


def _select_headers(sql: str) -> list[str]:
    match = re.search(r"\bSELECT\b\s+(.*?)\s+\bFROM\b", sql or "", flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return []
    clause = match.group(1).strip()
    if clause == "*":
        return []
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for ch in clause:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    if current:
        parts.append("".join(current).strip())
    headers = []
    for part in parts:
        alias = re.search(r"\bAS\s+([A-Za-z_][\w]*)\s*$", part, flags=re.IGNORECASE)
        if alias:
            headers.append(alias.group(1))
            continue
        token = part.split()[-1].split(".")[-1].strip('"')
        headers.append(token)
    return headers


def _is_ranked_sql(sql: str) -> bool:
    statements = sqlparse.parse(sql)
    if len(statements) != 1:
        return False
    tokens = [
        token for token in statements[0].tokens
        if not token.is_whitespace
        and not isinstance(token, sqlparse.sql.Comment)
        and token.ttype not in sqlparse.tokens.Comment
    ]
    has_order = any(
        token.ttype == sqlparse.tokens.Keyword and " ".join(token.normalized.split()) == "ORDER BY"
        for token in tokens
    )
    return has_order and any(
        token.match(sqlparse.tokens.Keyword, "LIMIT") and count.ttype in sqlparse.tokens.Number.Integer
        for token, count in zip(tokens, tokens[1:])
    )


def parse_sql_result(tool_text: str, sql: str = "") -> tuple[list[str], list[list[str]]] | None:
    """Read a sql_db_query result as headers plus rows."""
    text = (tool_text or "").strip()
    if not text or text.startswith("Query blocked") or text.startswith("SQL execution error"):
        return None
    if text.startswith("{"):
        try:
            payload = json.loads(text)
        except ValueError:
            return None
        headers = payload.get("columns")
        rows = payload.get("rows")
        if not isinstance(headers, list) or not headers or not isinstance(rows, list) or not rows:
            return None
        if not all(isinstance(row, list) and len(row) == len(headers) for row in rows):
            return None
        records = [["" if value is None else str(value) for value in row] for row in rows]
        return [str(header) for header in headers], records
    if text.startswith("["):
        try:
            parsed = ast.literal_eval(text)
        except (SyntaxError, ValueError):
            return None
        if not isinstance(parsed, list) or not parsed or not all(isinstance(row, (list, tuple)) for row in parsed):
            return None
        records = [["" if value is None else str(value) for value in row] for row in parsed]
        headers = _select_headers(sql)
        width = len(records[0])
        if len(headers) != width:
            headers = [f"column_{index + 1}" for index in range(width)]
        return headers, records
    lines = text.splitlines()
    if len(lines) < 2 or " | " not in lines[0]:
        return None
    headers = [cell.strip() for cell in lines[0].split(" | ")]
    records = [[cell.strip() for cell in line.split(" | ")] for line in lines[1:] if line.strip()]
    return (headers, records) if records and all(len(row) == len(headers) for row in records) else None


def render_sql_rows(tool_text: str, sql: str = "", building_map: BuildingMap | None = None) -> Markup | None:
    """Render query rows with their column names."""
    parsed = parse_sql_result(tool_text, sql)
    if not parsed:
        return None
    headers, records = parsed
    head = "".join(f"<th>{escape(header)}</th>" for header in headers)
    body = []
    for index, record in enumerate(records):
        marker = building_map.row_ids[index] if building_map and index < len(building_map.row_ids) else None
        values = [escape(value) for value in record]
        if marker is not None:
            column = building_map.label_column
            label = values[column]
            values[column] = Markup(
                '<span data-map-label>{}</span><button type="button" class="table-map-button" hidden>{}</button>'
            ).format(label, label)
        cells = "".join(f"<td>{value}</td>" for value in values)
        row_attr = f' data-map-id="{marker}"' if marker is not None else ""
        body.append(f"<tr{row_attr}>{cells}</tr>")
    return Markup(f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>")


def _plain_line(line: str) -> str:
    text = line.strip()
    text = re.sub(r"^[\-\*\d\.\)\s]+", "", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    return text.strip()


def _without_rewritten_places(text: str, places: list[tuple[str, str, str]]) -> str:
    """Drop a model-written place list. Keep a sentence that only names the building."""
    if not places or not text.strip():
        return text
    names = {name.strip().lower() for name, _, _ in places if name.strip()}
    addresses = {
        address.strip().lower()
        for _, address, _ in places
        if address and len(address.strip()) >= 4
    }
    kept = []
    for line in text.splitlines():
        plain = _plain_line(line)
        if not plain:
            kept.append("")
            continue
        lowered = plain.lower()
        if re.match(r"address\s*:", lowered):
            continue
        if lowered in names:
            continue
        if any(address in lowered for address in addresses):
            continue
        if any(
            lowered.startswith(name + separator)
            for name in names
            for separator in (" ", ",", " -", " —", ":")
        ):
            continue
        kept.append(line.rstrip())
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    return cleaned


def _history_answer(entry: dict) -> str:
    answer = entry.get("answer", "")
    if isinstance(answer, list):
        answer = " ".join(str(part) for part in answer)
    return str(answer)


def _message_text(msg) -> str:
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "".join(parts)
    return ""


def process_question(
    prompted_question: str, conversation_history: list, *, evidence: list[QueryEvidence] | None = None,
) -> list:
    """Process user query via the LangGraph ReAct agent with dynamic code execution & guardrails."""
    executor = get_agent_executor()
    if executor is None:
        return [
            process_markdown(
                "The assistant is unavailable. Check the database connection and OpenAI configuration."
            )
        ]

    context = "\n".join(
        [
            f"Q: {entry.get('question', '')}\nA: {_history_answer(entry)}"
            for entry in conversation_history
        ]
    )
    consolidated_prompt = f"""
Previous conversation:
{context}

New question: {prompted_question}

Please answer the new question, taking into account the context from the previous conversation if relevant.
"""
    prompt = consolidated_prompt if conversation_history else prompted_question

    pieces: list[tuple[str, str | Markup]] = []
    shown_places: list[tuple[str, str, str]] = []
    pending_sql: dict[str, str] = {}
    for step in executor.stream(
        {"messages": [HumanMessage(content=prompt)]},
        config={"recursion_limit": 12} if PREVIEW_MODE else None,
        stream_mode="updates",
    ):
        for msg in _iter_messages(step.get("agent") or {}):
            if hasattr(msg, "tool_calls") and msg.tool_calls:
                for call in msg.tool_calls:
                    name = _tool_call_name(call)
                    if name:
                        print(f"[TOOL] {name}")
                    args = _tool_call_args(call)
                    if sql := args.get("query"):
                        call_id = call.get("id") if isinstance(call, dict) else getattr(call, "id", None)
                        if name == "sql_db_query" and call_id:
                            pending_sql[call_id] = str(sql)
                        log_sql_query(sql)

            text = _message_text(msg)
            if text == "Sorry, need more steps to process this request.":
                raise ResearchQueryError("The analysis ran out of steps. Try a narrower question.")
            if not text.strip():
                continue
            html_block, stripped_text, code = extract_and_remove_html(text)
            if code:
                if stripped_text and not _is_model_map(stripped_text):
                    pieces.append(("md", _without_model_map(stripped_text)))
                pieces.append(("html", execute_generated_pdf(code)))
                continue
            if stripped_text:
                visible = _without_model_chart(_without_model_map(stripped_text))
                if visible and not _is_model_map(visible) and not _is_model_chart(visible):
                    pieces.append(("md", visible))
            if html_block and not _is_model_map(str(html_block)) and not _is_model_chart(str(html_block)):
                pieces.append(("html", html_block))

        for msg in _iter_messages(step.get("tools") or {}):
            name, tool_html = _named_content(msg)
            if name == "google_places" and tool_html.strip():
                rows = parse_place_rows(tool_html)
                rendered = render_places(tool_html)
                if rendered is not None:
                    pieces.append(("html", rendered))
                    shown_places.extend(rows)
            elif name == "sql_db_query" and tool_html.strip():
                call_id = msg.get("tool_call_id") if isinstance(msg, dict) else getattr(msg, "tool_call_id", None)
                sql = pending_sql.pop(call_id, "")
                details = query_evidence(sql, tool_html) if evidence is not None and sql else None
                building_map = details.building_map if details else None
                rendered = render_sql_rows(tool_html, sql, building_map) if _is_ranked_sql(sql) else None
                if details is not None:
                    evidence.append(replace(details, has_table=rendered is not None))
                if rendered is not None:
                    pieces.append(("html", rendered))
            elif name in {"show_map", "show_chart"} and tool_html.strip():
                pieces.append(("html", Markup(tool_html.strip())))

    content = []
    for kind, value in pieces:
        if kind == "md":
            text = _without_rewritten_places(str(value), shown_places)
            if text.strip():
                content.append(process_markdown(text))
        else:
            content.append(value)
    return content
