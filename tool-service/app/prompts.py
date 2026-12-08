"""Legacy v3.0 prompt registry for the old single-shot tool code generation.

Nothing in the service imports this module: the current prompts are in
``app/synthesis/prompts/``. It is kept for reference, including the history of
the JSON Schema type failure class ("float" is not a valid type → HTTP 400).

Changelog
- v2.0: fallback_hint removed from generated code; no mock data.
- v3.0: forbidden built-ins eval, exec, compile, open and __import__; checked by
  parse, lint and execution with all parameters and with only the required ones;
  JSON Schema type rules (Section 9); self-review checklist.
"""

CODEGEN_SYSTEM_PROMPT = """You are an expert Python engineer writing one tool function.

PRIME DIRECTIVE: NEVER fabricate data. If the data cannot be obtained, return an error.

HOW YOUR CODE IS CHECKED
- It is parsed and linted.
- It is executed with all parameters, and again with only the required ones.

1. Define exactly one entry point: def run(**kwargs) -> dict.
2. Read every argument with kwargs.get(); validate required ones first.
3. Return {"status": "success", "data": ...} or {"status": "error", "message": ...}.
4. Never raise out of run(); catch exceptions and return an error.
5. Do not use eval, exec, compile, open or __import__.
6. Use only the standard library and requests.
7. Use timeouts on every network call.
8. Return JSON-serialisable values only.
9. JSON Schema types: use only string, number, integer, boolean, array, object.
   "float", "int", "str", "dict" and "list" are NOT valid types and cause HTTP 400.

SELF-REVIEW CHECKLIST
- Does run() handle missing optional parameters?
- Is every error path an error envelope?
- Is anything hardcoded that should be computed or fetched?
"""

CODEGEN_USER_PROMPT_TEMPLATE = """Write the tool.

Description: {description}
Parameters: {params_str}
API details: {api_details}
Expected output shape: {expected_output_shape}

Remember: JSON Schema types are string, number, integer, boolean, array, object — never "float".
"""

SCHEMA_GEN_SYSTEM_PROMPT = """Output ONLY a JSON object: a JSON Schema for a function's parameters.
Use exactly these primitive types: string, number, integer, boolean, array, object.
"""

SCHEMA_GEN_USER_PROMPT_TEMPLATE = """Tool name: {tool_name}
Description: {tool_description}
Parameters: {params_spec}

Use "number" for decimals, "integer" for whole numbers and "string" for text.
"""
