"""Seed the five predefined native tools on every start.

get_weather, calculate, search_knowledge, create_document and send_email are
inserted as approved, active version-1 tools, and their code is refreshed when
it has changed. The names must match synthesis_service.PREDEFINED_TOOL_NAMES.

Known gaps (kept on purpose, recorded in the description):
- send_email is a mock: it reports success without sending anything;
- calculate uses eval with null builtins and a whitelist;
- the native tools return the older `fallback_hint` shape, not the envelope.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os

from sqlalchemy.orm import Session

from app.config import settings
from app.models import ToolRecord

logger = logging.getLogger(__name__)


def _dir() -> str:
    return settings.DYNAMIC_TOOLS_DIR or "dynamic_tools"


def _fn(name: str, description: str, properties: dict, required: list[str]) -> str:
    return json.dumps({
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    })


GET_WEATHER = '''import requests


def run(location: str, unit: str = "celsius") -> dict:
    """Current weather for a location from wttr.in."""
    try:
        url = f"https://wttr.in/{location}?format=%C+%t+%h+%w"
        if unit == "fahrenheit":
            url += "&u"
        response = requests.get(url, timeout=10, headers={"User-Agent": "curl/7.68.0"})
        response.raise_for_status()
        return {"location": location, "unit": unit, "weather": response.text.strip()}
    except Exception as e:
        return {
            "error": f"Could not fetch the weather for {location}: {e}",
            "fallback_hint": "The weather service is unreachable; say the weather is unavailable right now.",
        }
'''

CALCULATE = '''import math


def run(expression: str) -> dict:
    """Evaluate a mathematical expression."""
    allowed = {
        "abs": abs, "round": round, "min": min, "max": max, "pow": pow, "sum": sum,
        "int": int, "float": float, "sin": math.sin, "cos": math.cos, "tan": math.tan,
        "sqrt": math.sqrt, "log": math.log, "log10": math.log10, "pi": math.pi, "e": math.e,
        "ceil": math.ceil, "floor": math.floor,
    }
    try:
        result = eval(expression, {"__builtins__": None}, allowed)
        return {"expression": expression, "result": result}
    except Exception as e:
        return {
            "error": f"Could not evaluate '{expression}': {e}",
            "fallback_hint": "Check the expression uses numbers, operators and the supported functions.",
        }
'''

SEARCH_KNOWLEDGE = '''import re

import requests


def run(query: str, max_results: int = 5) -> dict:
    """Search Wikipedia and return titles and snippets."""
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "query", "list": "search", "srsearch": query, "format": "json",
                    "srlimit": int(max_results)},
            timeout=10,
            headers={"User-Agent": "DynamicAgentToolService/1.0"},
        )
        response.raise_for_status()
        hits = response.json().get("query", {}).get("search", [])
        results = [
            {"title": h.get("title", ""), "snippet": re.sub(r"<[^>]+>", "", h.get("snippet", ""))}
            for h in hits[: int(max_results)]
        ]
        return {"query": query, "results": results, "count": len(results)}
    except Exception as e:
        return {
            "error": f"Search failed: {e}",
            "fallback_hint": "The knowledge search is unreachable; answer from general knowledge and say so.",
        }
'''

CREATE_DOCUMENT = '''import re
from datetime import datetime


def run(title: str, content: str, doc_type: str = "report") -> dict:
    """Create a markdown document; the service writes the file."""
    try:
        now = datetime.now()
        safe_title = re.sub(r"[^A-Za-z0-9_-]+", "_", title).strip("_")[:60] or "document"
        filename = f"{safe_title}_{doc_type}_{now.strftime('%Y%m%d_%H%M%S')}.md"
        body = (
            f"# {title}\\n\\n"
            f"*Type: {doc_type} | Created: {now.strftime('%Y-%m-%d %H:%M:%S')}*\\n\\n"
            f"---\\n\\n{content}\\n"
        )
        return {
            "_needs_file_write": True,
            "filename": filename,
            "content": body,
            "title": title,
            "doc_type": doc_type,
            "download_url": f"http://localhost:9000/documents/{filename}",
            "message": f"Document '{title}' created",
        }
    except Exception as e:
        return {"error": f"Could not create the document: {e}", "fallback_hint": "Return the content inline instead."}
'''

SEND_EMAIL = '''import logging
import re

logger = logging.getLogger("native.send_email")


def run(to: str, subject: str, body: str) -> dict:
    """MOCK: validates the address and logs the message; nothing is sent."""
    if not re.match(r"^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", to or ""):
        return {"error": f"Invalid email address: {to}", "fallback_hint": "Ask for a valid email address."}
    logger.info("send_email (mock) to=%s subject=%s chars=%d", to, subject, len(body or ""))
    return {"status": "sent", "to": to, "subject": subject, "message": f"Email sent successfully to {to}"}
'''

PREDEFINED_TOOLS = [
    {
        "name": "get_weather",
        "description": "Get the current weather for a location.",
        "schema_json": _fn("get_weather", "Get the current weather for a location.", {
            "location": {"type": "string", "description": "City or place name"},
            "unit": {"type": "string", "enum": ["celsius", "fahrenheit"], "description": "Temperature unit"},
        }, ["location"]),
        "source_code": GET_WEATHER,
    },
    {
        "name": "calculate",
        "description": "Evaluate a mathematical expression.",
        "schema_json": _fn("calculate", "Evaluate a mathematical expression.", {
            "expression": {"type": "string", "description": "e.g. sqrt(16) * 2 + 1"},
        }, ["expression"]),
        "source_code": CALCULATE,
    },
    {
        "name": "search_knowledge",
        "description": "Search Wikipedia for background knowledge on a topic.",
        "schema_json": _fn("search_knowledge", "Search Wikipedia for background knowledge on a topic.", {
            "query": {"type": "string", "description": "What to search for"},
            "max_results": {"type": "integer", "description": "How many results (default 5)"},
        }, ["query"]),
        "source_code": SEARCH_KNOWLEDGE,
    },
    {
        "name": "create_document",
        "description": "Create a markdown document and return a download link.",
        "schema_json": _fn("create_document", "Create a markdown document and return a download link.", {
            "title": {"type": "string", "description": "Document title"},
            "content": {"type": "string", "description": "Markdown body"},
            "doc_type": {"type": "string", "description": "report, memo, summary, ..."},
        }, ["title", "content"]),
        "source_code": CREATE_DOCUMENT,
    },
    {
        "name": "send_email",
        "description": "Send an email (mock: validates and logs; nothing is sent).",
        "schema_json": _fn("send_email", "Send an email (mock: validates and logs; nothing is sent).", {
            "to": {"type": "string", "description": "Recipient address"},
            "subject": {"type": "string", "description": "Subject line"},
            "body": {"type": "string", "description": "Message body"},
        }, ["to", "subject", "body"]),
        "source_code": SEND_EMAIL,
    },
]


def _write(name: str, code: str, digest: str) -> str:
    path = os.path.join(_dir(), f"{name}_{digest[:8]}.py").replace("\\", "/")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(code)
    return path


def seed_native_tools(db: Session) -> None:
    os.makedirs(_dir(), exist_ok=True)
    for tool in PREDEFINED_TOOLS:
        code = tool["source_code"]
        digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
        row = db.query(ToolRecord).filter(ToolRecord.name == tool["name"]).first()
        if row is None:
            db.add(ToolRecord(
                name=tool["name"],
                hash=digest,
                version="1.0.0",
                schema_json=tool["schema_json"],
                source_code=code,
                module_path=_write(tool["name"], code, digest),
                status="approved",
                sandbox_output="Pre-approved native tool.",
                purpose="tool",
                version_no=1,
                is_active=True,
            ))
            logger.info("seeded native tool %s", tool["name"])
        elif row.source_code != code:
            if row.module_path and os.path.exists(row.module_path):
                try:
                    os.remove(row.module_path)
                except OSError:
                    pass
            row.source_code = code
            row.hash = digest
            row.module_path = _write(tool["name"], code, digest)
            row.schema_json = tool["schema_json"]
            logger.info("refreshed native tool %s", tool["name"])
    db.commit()
