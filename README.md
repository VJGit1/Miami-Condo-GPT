<div align="center">

<img src="static/images/logo.webp" alt="Miami Condo GPT logo" width="120" height="120">

# Miami Condo GPT

Ask questions about Miami condo sales in plain English and get answers you can check.

[**Live demo**](https://condo-gpt-preview.vercel.app/) · [Data model](#data-model) · [Run locally](#run-locally)

[![Python](https://img.shields.io/badge/python-3.12-3776AB.svg?logo=python&logoColor=white)](.python-version)
[![LangGraph](https://img.shields.io/badge/agent-LangGraph-orange.svg)](main.py)
[![PostgreSQL](https://img.shields.io/badge/database-PostgreSQL-336791.svg?logo=postgresql&logoColor=white)](deploy/schema.sql)
[![Tests](https://img.shields.io/badge/tests-56%20passing-success.svg)](tests/)

</div>

![CondoGPT answering "Which buildings on Collins Avenue had the most sales in 2024?" with a ranked table and the filters behind it](docs/demo.png)

## What it does

- **Answers market questions** such as sale counts, median prices, and average prices, overall, by year, or by building, filtered by year range, building, or street.
- **Shows its work.** Every answer lists the filters, the row count, and the exact SQL that produced it.
- **Charts results** on request.
- **Maps buildings in 3D.** Building names in an answer link to numbered pins on a MapLibre map.
- **Covers** 28,850 recorded sales across 67 buildings and 11,020 units (1971–2024) in Miami Beach, South Beach, and South of Fifth.

Try asking:

- Which buildings on Collins Avenue had the most sales in 2024?
- What was the median condo sale price in 2023?
- Chart annual condo sales from 2015 to 2024.

## Two modes

The repo runs in two modes. The **public demo** is intentionally narrow: the model never writes SQL. The **local agent** is the full research assistant.

| | Public demo (Vercel + Neon) | Local agent |
| :--- | :--- | :--- |
| What the model does | Picks a metric, grouping, and filters from a fixed menu | Writes SQL and calls tools in a ReAct loop |
| SQL | Prewritten templates with bound parameters | Model-written, checked by the SQL gateway |
| Database access | Read-only role limited to two views | Read-only user on the full schema |
| Extras | Charts, 3D building map | Building-name search (FAISS), Google Maps, schools and commute times, charts, 3D map, PDF reports, voice (Groq) |

## How a question is answered (public demo)

```mermaid
flowchart LR
    Q([Question]) --> C["GPT-4o-mini classifier<br/>returns a validated choice"]
    C -->|unsupported| R["Suggest a supported question"]
    C -->|metric + filters| T["Prewritten SQL template<br/>bound parameters"]
    T --> G["SQL gateway<br/>read-only, 5 s timeout, row cap"]
    G --> DB[("Neon Postgres<br/>condo_public views")]
    DB --> A["Table, chart,<br/>and the SQL used"]
```

The model's output is a [Pydantic](research.py) object (`metric`, `group_by`, years, building, street, chart). Anything outside that menu comes back as `unsupported`, and query results never go back into the model.

## Local agent

```mermaid
flowchart LR
    U([Question]) --> AG["LangGraph ReAct agent<br/>GPT-4o-mini"]
    AG --> SQL["sql_db_query<br/>via SQL gateway"] --> PG[("PostgreSQL")]
    AG --> FN["Building-name search<br/>FAISS"]
    AG --> GM["Google Places,<br/>Geocoding, Directions"]
    AG --> OUT["Answer: tables,<br/>charts, maps, PDF"]
```

The [SQL gateway](sql_gateway.py) allows one `SELECT`/`WITH` statement, blocks write and admin keywords and risky functions (`pg_sleep`, `dblink`, `pg_read_file`), caps `LIMIT` at 1,000, and runs every query in a read-only transaction with a 5-second timeout.

PDF reports follow the same idea: the agent passes a title, paragraphs, and table rows to `create_pdf_report`, and [a fixed ReportLab layout](pdf_report.py) renders them. Model output is never executed as code.

## Data model

![Entity relationship diagram for the market, building, unit, and sale tables](docs/condo-erd.svg)

Each sale belongs to a unit, each unit to a building, and each building to a market. The public demo reads only two views: `eligible_sales` (approved buildings, flagged records removed) and `coverage` (totals and date range). See [`deploy/schema.sql`](deploy/schema.sql) and [`deploy/public-analytics.sql`](deploy/public-analytics.sql).

## Run locally

Requires Python 3.12, PostgreSQL 14+, and an OpenAI API key. Google Maps and Groq keys are optional.

```powershell
git clone https://github.com/VJGit1/Miami-Condo-GPT.git
cd Miami-Condo-GPT
py -3.12 -m venv venv
.\venv\Scripts\Activate.ps1          # macOS/Linux: source venv/bin/activate
pip install -r requirements-local.txt
Copy-Item .env.example .env          # macOS/Linux: cp .env.example .env
```

Create a database and a read-only user, then load your data:

```sql
CREATE DATABASE condo_gpt;
CREATE USER readonly_user WITH PASSWORD 'your_password';
GRANT CONNECT ON DATABASE condo_gpt TO readonly_user;
\c condo_gpt
GRANT USAGE ON SCHEMA public TO readonly_user;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO readonly_user;
```

To practice without real records, load the schema and fictional demo data with `psql -d condo_gpt -f deploy/schema.sql -f deploy/demo.sql`. Then start the app and open <http://localhost:5000>:

```powershell
python server.py
```

| Variable | Purpose |
| :--- | :--- |
| `OPENAI_API_KEY` | GPT-4o-mini and embeddings |
| `FLASK_SECRET` | Signs session cookies |
| `DATABASE_URL` | Hosted Postgres URI (required on Vercel). Locally you can use `PG_USER`, `PG_PASSWORD`, `PG_HOST`, `PG_PORT`, `PG_DB` instead |
| `GPLACES_API_KEY` | Optional. Server-side Google key for Places, Geocoding, Directions |
| `GMAPS_BROWSER_API_KEY` | Optional. Browser key restricted to your domain for Maps JavaScript |
| `GROQ_API_KEY` | Optional. Voice input and output |

To deploy your own public demo, follow [`deploy/VERCEL_PREVIEW.md`](deploy/VERCEL_PREVIEW.md).

## Tests

```powershell
python -m unittest discover -s tests
```

The 56 tests need no database or API keys. They cover the SQL gateway, the public research templates, map matching, the preview routes, HTML sanitizing, PDF reports, tool schemas, and voice handling.

## Project layout

```
server.py         Flask routes, sessions, public-demo flow
app.py            Vercel entry point (forces public-demo mode)
main.py           Agent setup, classifier, HTML sanitizing, PDF export
research.py       Public-demo query templates and answer evidence
sql_gateway.py    SQL validation, row cap, read-only timeout
tools.py          Agent tools (SQL, FAISS, Google Maps, charts, PDF)
pdf_report.py     Fixed-layout PDF rendering
map_locations.py  Matches answer rows to building coordinates
building_locations.json  Building coordinates for the 3D map
prefix.py         Agent system prompt
boilerplate.py    Few-shot SQL and map snippets for the agent
voice_groq.py     Speech-to-text and text-to-speech
templates/ static/  Web UI
deploy/           Hosted schema, views, demo data, Vercel guide
docs/             README images
tests/            Unit tests
```

## Data source

Sales records come from [Condo Cube](https://condo-cube.com/).
