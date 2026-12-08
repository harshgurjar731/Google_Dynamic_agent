"""``DatabaseQueryLayer``: turns each workflow step on a user database into one SQL
statement written against the real schema, test-run, saved as a query activity and bound.

It runs first in the build stage, before ``ActivityGapLayer``, which skips the steps bound
here (generated code may not open a database connection). A step with no sound
statement is handed to an agent with the database tools; a failure never stops the plan.
Writes are not test-run (they would change data); their mode must match the
connection's access.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.layer import NextFn
from app.layers.workflow.base import WorkflowStepLayer

logger = logging.getLogger(__name__)

BINDINGS_KEY = "database_query_bindings"

_SYSTEM = """You write ONE SQL statement that performs a workflow step against the user's database.

Rules:
- Use only the tables and columns in SCHEMA, in the given SQL DIALECT.
- One statement. No schema changes (CREATE, DROP, ALTER, TRUNCATE, GRANT). Write (INSERT/UPDATE/DELETE) only when the
  step must change data and ACCESS is read_write.
- Every value from the step's input is a named bind parameter (:name); never inline input values.
- "param_map" maps each parameter to the dotted path of the value in the step's input object
  (e.g. {"customer_id": "application.customer_id"}).
- "returns" is "one" when the step expects a single row, else "many". "output_path" is the field of the step's output
  record that receives the rows (or the row), or "" to return the rows as they are.
- Select only the columns the output record needs, with aliases matching its field names.

Return JSON:
{"sql": "...", "param_map": {"param": "input.path"}, "returns": "one" | "many", "output_path": "field or empty",
 "description": "one sentence: what the query does", "reasoning": "one sentence"}"""

_USER = """STEP: {name}
PURPOSE: {purpose}

SQL DIALECT: {dialect}
CONNECTION: {connection} (ACCESS: {access})
SCHEMA:
{schema}

STEP INPUT (JSON Schema):
{input_schema}

STEP OUTPUT (JSON Schema):
{output_schema}"""

_DIALECTS = {"postgresql": "PostgreSQL", "mysql": "MySQL", "mariadb": "MariaDB", "sqlite": "SQLite",
             "mssql": "Microsoft SQL Server (T-SQL)", "oracle": "Oracle"}


def _dialect(engine: Optional[str]) -> str:
    return _DIALECTS.get(str(engine or "").lower(), str(engine or "ANSI SQL"))


class DatabaseQueryLayer(WorkflowStepLayer):
    name = "database_query"
    label = "Write database queries"
    detail = "One tested SQL statement per step that reads or writes the user's database."

    def should_run(self, ctx: PipelineContext) -> bool:
        from app.build_prereqs.apply import DATABASE_STEPS_KEY

        return super().should_run(ctx) and bool(ctx.metadata.get(DATABASE_STEPS_KEY))

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.build_prereqs.apply import DATABASE_STEPS_KEY

        spec = ctx.workflow_spec
        caps = {c.id: c for c in spec.capabilities or []}
        steps: Dict[str, Dict[str, Any]] = ctx.metadata.get(DATABASE_STEPS_KEY) or {}
        done, handed = [], []
        for cap_id, info in steps.items():
            cap = caps.get(cap_id)
            if cap is None or cap.kind != "activity":
                continue
            ctx.emit("status", {"message": f"Writing the database query for '{cap.name}'…"})
            try:
                query = await self._build(ctx, cap, info)
            except Exception as exc:  # noqa: BLE001 - never stops the plan
                logger.warning("database query for %s failed: %s", cap_id, exc)
                query = None
                error = str(exc)
            else:
                error = ""
            if query is None:
                self._hand_to_agent(ctx, cap, info, error)
                handed.append({"capability_id": cap_id, "error": error[:300]})
                continue
            self._bind(ctx, cap, query)
            done.append({"capability_id": cap_id, "tool_name": query["name"], "mode": query.get("mode"),
                         "sql": query.get("sql")})
        ctx.emit("database_queries", {"queries": done, "handed_to_agent": handed})
        ctx.set_layer_summary(self.name, f"{len(done)} query activit(ies) saved"
                                         + (f"; {len(handed)} step(s) handed to an agent" if handed else "") + ".")
        return await next(ctx)

    async def _build(self, ctx: PipelineContext, cap: Any, info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        from app.db_connections import engines
        from app.db_connections import queries as db_queries
        from app.db_connections import store as db_store
        from app.layers.workflow import data_contract_layer as dc

        conn = await asyncio.to_thread(db_store.get, info.get("connection"), True)
        if not conn:
            raise LookupError(f"The database connection {info.get('connection')} does not exist.")
        schema = await asyncio.to_thread(db_store.schema_text, conn["name"], info.get("tables") or None)
        input_schema = dc.input_schema_for(ctx.workflow_spec, cap.id) or {"type": "object", "properties": {
            i: {"type": "object"} for i in cap.inputs or []}}
        output_schema = dc.output_schema_for(ctx.workflow_spec, cap.id)
        user = _USER.format(name=cap.name, purpose=cap.purpose, dialect=_dialect(conn.get("engine")),
                            connection=conn["name"], access=conn.get("access"), schema=schema,
                            input_schema=json.dumps(input_schema, ensure_ascii=False)[:6000],
                            output_schema=json.dumps(output_schema, ensure_ascii=False)[:6000] if output_schema
                            else "(not fixed — return the rows)")
        error = ""
        for attempt in range(2):
            prompt = user if not error else f"{user}\n\nYOUR PREVIOUS STATEMENT FAILED:\n{error}\nFix it."
            data = await self._ask(ctx, prompt)
            sql = str((data or {}).get("sql") or "").strip()
            param_map = {str(k): str(v) for k, v in ((data or {}).get("param_map") or {}).items()}
            kind = engines.classify(sql)
            problems = []
            if kind in ("multiple", "destructive"):
                problems.append("It must be one statement that reads or changes rows, with no schema changes.")
            if kind == "write" and conn.get("access") != "read_write":
                problems.append(f"The statement changes data, but {conn['name']} is read-only.")
            problems += db_queries.check_param_map(sql, param_map, input_schema)
            if not problems and kind == "read":
                try:
                    url = await asyncio.to_thread(db_store.url_for, conn["name"])
                    params = {p: None for p in engines.bound_parameters(sql)}
                    await asyncio.to_thread(engines.run, url, sql, params, False, 5)
                except LookupError as exc:
                    logger.info("query for %s not test-run: %s", cap.id, exc)  # deferred connection
                except Exception as exc:  # noqa: BLE001
                    problems.append(f"The test run failed: {exc}")
            if problems:
                error = "; ".join(problems)
                continue
            return await asyncio.to_thread(
                db_queries.save, conn["name"], sql, str(data.get("description") or cap.purpose)[:500], input_schema,
                output_schema, str(data.get("returns") or "many"), param_map, str(data.get("output_path") or ""),
                engines.DEFAULT_MAX_ROWS, ctx.workflow_spec.workflow_name, cap.id, cap.name)
        raise ValueError(error or "No sound statement could be written.")

    async def _ask(self, ctx: PipelineContext, user: str) -> Dict[str, Any]:
        from app import llm_routes
        from app.core.decision import decide, parse_json

        raw = await decide(ctx.client, llm_routes.route_for("database_query"), _SYSTEM, user, phase=self.name)
        data = parse_json(raw)
        if not isinstance(data, dict):
            raise ValueError("The query decision did not return JSON.")
        return data

    def _bind(self, ctx: PipelineContext, cap: Any, query: Dict[str, Any]) -> None:
        from app.db_connections import queries as db_queries

        ctx.metadata.setdefault("activity_bindings", {})[cap.id] = query["name"]
        ctx.metadata.setdefault(BINDINGS_KEY, {})[cap.id] = query["name"]
        ctx.metadata.setdefault("activity_versions", {})[cap.id] = query.get("version") or 1
        inv = ctx.workflow_spec.inventory if isinstance(ctx.workflow_spec.inventory, dict) else {}
        ctx.workflow_spec.inventory = inv
        acts = inv.setdefault("activities", [])
        if not any(a.get("name") == query["name"] for a in acts):
            entry = db_queries.catalogue_entry(query)
            acts.append({"name": entry["name"], "description": entry["description"],
                         "parameters": entry["input_schema"] or {}, "required": list((entry["input_schema"] or {})
                                                                                    .get("required") or []),
                         "output_schema": entry["output_schema"], "version": entry["version"]})
        cap.mode_rationale = ((cap.mode_rationale or "") + f" Runs the saved query {query['name']}.").strip()

    def _hand_to_agent(self, ctx: PipelineContext, cap: Any, info: Dict[str, Any], error: str) -> None:
        cap.kind = "agent"
        cap.agent_needs_tools = True
        cap.mode_rationale = ((cap.mode_rationale or "") + f" No sound SQL statement could be written for "
                              f"{info.get('connection')}, so an agent with the database tools does this step.").strip()
        ctx.metadata.setdefault("build_issues", []).append({
            "severity": "warning", "code": "database.handed_to_agent", "step_id": cap.id,
            "message": f"No sound query could be written for '{cap.name}' on {info.get('connection')} "
                       f"({error[:200] or 'no statement'}); an agent with the database tools does it instead."})
