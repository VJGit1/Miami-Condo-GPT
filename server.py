# app.py
import os
import re
from uuid import uuid4
from functools import lru_cache
from dotenv import load_dotenv

load_dotenv()

import sqlparse
from flask import Flask, abort, jsonify, render_template, request, send_from_directory, session
from langgraph.errors import GraphRecursionError
from markupsafe import Markup
from openai import OpenAIError
from sqlalchemy.exc import SQLAlchemyError

from map_locations import answer_building_map
from main import (
    GENERATED_DIR, PREVIEW_MODE, classify_public_question, database_url, get_agent_executor,
    get_database, parse_sql_result, process_markdown, process_question, render_sql_rows,
)
from research import ResearchQueryError, collins_ranking, collins_ranking_year, database_coverage, public_research
from tools import ShowChartTool
from voice_groq import VoiceConfigError, load_speech_models, synthesize_speech, transcribe_audio

app = Flask(__name__)


app.secret_key = os.getenv("FLASK_SECRET")

if PREVIEW_MODE:
    app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=16 * 1024)


def format_sql(sql):
    return sqlparse.format(sql, reindent=True, keyword_case="upper")


MAX_CONTEXT_LENGTH = 3  # Number of previous exchanges to keep
MAX_STORED_ANSWER = 1500
PDF_NAME = re.compile(r"^[0-9a-f]{32}\.pdf$")


def plain_text_answer(result) -> str:
    """Store a short plain-text answer so the session cookie stays small."""
    if not result:
        return ""
    parts = []
    for item in result:
        text = re.sub(r"<[^>]+>", " ", str(item))
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            parts.append(text)
    combined = "\n".join(parts)
    if len(combined) > MAX_STORED_ANSWER:
        return combined[:MAX_STORED_ANSWER] + "..."
    return combined


def result_includes_map(result) -> bool:
    if not result:
        return False
    for item in result:
        text = str(item)
        if 'id="map"' in text or "id='map'" in text or "initMap" in text:
            return True
    return False


def get_conversation_history():
    if "conversation_history" not in session:
        session["conversation_history"] = []
    return session["conversation_history"]


def add_to_conversation_history(question, answer):
    history = get_conversation_history()
    history.append({"question": question, "answer": answer})
    if len(history) > MAX_CONTEXT_LENGTH:
        history.pop(0)
    session["conversation_history"] = history


@app.route("/downloads/<filename>")
def download_pdf(filename):
    if PREVIEW_MODE:
        abort(404)
    safe_name = os.path.basename(filename)
    if safe_name != filename or not PDF_NAME.fullmatch(safe_name):
        abort(404)
    directory = os.path.abspath(GENERATED_DIR)
    file_path = os.path.abspath(os.path.join(directory, safe_name))
    if os.path.commonpath([directory, file_path]) != directory or not os.path.isfile(file_path):
        abort(404)
    return send_from_directory(directory, safe_name, as_attachment=True)


@app.route("/voice/transcribe", methods=["POST"])
def voice_transcribe():
    if PREVIEW_MODE:
        abort(404)
    audio = request.files.get("audio")
    if audio is None:
        return jsonify(error="Record a short question and try again."), 400
    payload = audio.read()
    if not payload:
        return jsonify(error="Record a short question and try again."), 400
    try:
        text = transcribe_audio(payload, audio.filename or "audio.wav", audio.mimetype or "audio/wav")
    except VoiceConfigError as exc:
        return jsonify(error=str(exc)), 503
    return jsonify(text=text)


@app.route("/voice/speak", methods=["POST"])
def voice_speak():
    if PREVIEW_MODE:
        abort(404)
    payload = request.get_json(silent=True) or {}
    text = payload.get("text") if isinstance(payload, dict) else ""
    if not str(text or "").strip():
        return jsonify(error="Nothing to speak."), 400
    try:
        audio = synthesize_speech(str(text))
    except VoiceConfigError as exc:
        return jsonify(error=str(exc)), 503
    return audio, 200, {"Content-Type": "audio/wav"}


@app.get("/healthz")
def health():
    checks = {
        "session": "configured" if app.secret_key else "missing",
        "openai": "configured" if os.getenv("OPENAI_API_KEY") else "missing",
        "database": "missing",
    }
    try:
        if (url := database_url()) is not None:
            get_database(url).run("SELECT 1")
            checks["database"] = "reachable"
    except Exception as exc:
        app.logger.warning("Database health check failed (%s)", type(exc).__name__)
        checks["database"] = "unavailable"
    ready = checks == {"session": "configured", "openai": "configured", "database": "reachable"}
    return jsonify(status="ready" if ready else "unavailable", checks=checks), 200 if ready else 503


@lru_cache(maxsize=1)
def coverage_for(url):
    return database_coverage(get_database(url))


def overview():
    try:
        url = database_url()
        return coverage_for(url) if url is not None else None
    except Exception as exc:
        app.logger.warning("Database overview unavailable (%s)", type(exc).__name__)
        return None


def run_public_research(question, history, evidence):
    year = collins_ranking_year(question)
    lookup = None if year is not None else classify_public_question(question, history)
    if year is None and (lookup is None or lookup.metric == "unsupported"):
        return [process_markdown(
            "Try asking for sale counts, median prices, or average prices by building or year. "
            "You can also narrow your question to a street or range of years."
        )]

    try:
        url = database_url()
        if url is None:
            raise ResearchQueryError("The condo database is temporarily unavailable.")
        if year is not None:
            output, details = collins_ranking(get_database(url), year)
        else:
            output, details = public_research(get_database(url), lookup)
    except SQLAlchemyError as exc:
        app.logger.warning("Public research database unavailable (%s)", type(exc).__name__)
        raise ResearchQueryError("The condo database could not complete the lookup. Try again.") from exc

    evidence.append(details)
    table = render_sql_rows(output, building_map=details.building_map)
    if table is None:
        return [process_markdown("No qualifying sales matched those filters.")]
    result = [table]
    if lookup is not None and lookup.chart:
        headers, rows = parse_sql_result(output)
        if lookup.group_by == "year":
            rows.reverse()
        labels = [row[0] for row in rows] if lookup.group_by != "overall" else [headers[0]]
        result.append(Markup(ShowChartTool().invoke({"labels": labels, "values": [float(row[-1]) for row in rows]})))
    return result


def run_research(question, history, evidence):
    if PREVIEW_MODE:
        return run_public_research(question, history, evidence)

    if get_agent_executor() is None:
        raise ResearchQueryError("The assistant is unavailable. Check the database and OpenAI configuration.")
    result = process_question(question, history, evidence=evidence)
    if evidence and all(item.row_count is None for item in evidence):
        raise ResearchQueryError("The database queries failed. Try rephrasing your question.")
    if not result:
        raise ResearchQueryError("The analysis returned no answer. Try rephrasing your question.")
    return result


@app.route("/", methods=["GET", "POST"])
def index():
    result, error, status = None, None, 200
    submitted_question = ""
    evidence = []
    prior_history = []
    if app.secret_key:
        if "user_id" not in session:
            session["user_id"] = str(uuid4())
        prior_history = list(get_conversation_history())
    if request.method == "POST":
        question = request.form.get("question", "").strip()
        submitted_question = question
        if not app.secret_key:
            error, status = "The assistant is unavailable. Set FLASK_SECRET to enable sessions.", 503
        elif request.form.get("sign_out"):
            session.clear()
            prior_history = []
        elif not question or (PREVIEW_MODE and len(question) > 1000):
            error, status = "Enter a question up to 1,000 characters." if PREVIEW_MODE else "Enter a question.", 400
        else:
            try:
                result = run_research(question, prior_history, evidence)
                answer = plain_text_answer(result)
                if PREVIEW_MODE:
                    question, answer = question[:250], answer[:500]
                add_to_conversation_history(question, answer)
            except ResearchQueryError as exc:
                error, status = str(exc), 502
            except (OpenAIError, GraphRecursionError) as exc:
                app.logger.warning("Assistant request failed (%s)", type(exc).__name__)
                error, status = "The assistant could not complete the request. Try a shorter question.", 502

    building_map = answer_building_map(evidence) if result else None
    browser_key = None if PREVIEW_MODE else os.getenv("GMAPS_BROWSER_API_KEY")
    return render_template(
        "index.html",
        gmaps_api_key=browser_key,
        result=result,
        error=error,
        submitted_question=submitted_question,
        evidence=evidence,
        building_map=building_map,
        coverage=overview(),
        conversation_history=prior_history,
        include_map=bool(browser_key) and result_includes_map(result),
        preview_mode=PREVIEW_MODE,
    ), status


if __name__ == "__main__":
    try:
        load_speech_models()
    except VoiceConfigError as exc:
        print(exc)
    app.run(debug=os.getenv("FLASK_DEBUG") == "1")
