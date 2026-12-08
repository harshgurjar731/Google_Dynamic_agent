"""The single source of what generated code may import and call.

The codegen prompt renders its allowed/forbidden sections from these lists and
the static verifier (V1) enforces them, so the two can never disagree.
"""
from __future__ import annotations

ALLOWED_STDLIB: tuple[str, ...] = (
    "json", "re", "math", "cmath", "datetime", "calendar", "zoneinfo", "hashlib",
    "hmac", "base64", "binascii", "urllib", "html", "csv", "io", "collections",
    "itertools", "functools", "decimal", "fractions", "statistics", "uuid",
    "string", "textwrap", "difflib", "typing", "dataclasses", "enum", "copy",
    "operator", "time", "random", "unicodedata", "numbers", "bisect", "heapq",
    "xml", "ipaddress", "email",
)

# Must match sandbox_requirements.txt.
ALLOWED_THIRD_PARTY: dict[str, str] = {
    "requests": "requests",
    "pandas": "pandas",
    "numpy": "numpy",
    "bs4": "beautifulsoup4 (import bs4)",
    "lxml": "lxml",
}

FORBIDDEN_MODULES: tuple[str, ...] = (
    "os", "subprocess", "socket", "shutil", "sys", "ctypes", "multiprocessing",
    "threading", "signal", "importlib", "pathlib", "tempfile", "glob", "asyncio",
    "pickle", "marshal", "shelve", "dbm", "pty", "tty", "termios", "fcntl",
    "resource", "builtins", "inspect", "gc", "code", "codeop", "runpy", "sqlite3",
    "sqlalchemy", "http", "ftplib", "smtplib", "telnetlib", "socketserver",
    "concurrent", "atexit", "platform", "webbrowser", "zipimport",
)

FORBIDDEN_BUILTINS: tuple[str, ...] = (
    "eval", "exec", "compile", "open", "__import__", "vars", "locals", "globals",
    "setattr", "delattr", "input", "breakpoint", "exit", "quit", "memoryview",
)

# `__class__` is deliberately allowed: `e.__class__.__name__` is idiomatic.
FORBIDDEN_ATTRIBUTES: tuple[str, ...] = (
    "__subclasses__", "__globals__", "__builtins__", "__code__", "__bases__",
    "__mro__", "__getattribute__", "__loader__", "__spec__",
)

NONDETERMINISTIC_FOR_ACTIVITIES: tuple[str, ...] = ("random", "uuid", "requests")


def module_root(name: str) -> str:
    return (name or "").split(".", 1)[0]


def is_allowed_module(name: str) -> bool:
    root = module_root(name)
    if root in FORBIDDEN_MODULES:
        return False
    return root in ALLOWED_STDLIB or root in ALLOWED_THIRD_PARTY


def render_imports_section() -> str:
    third = ", ".join(ALLOWED_THIRD_PARTY.values())
    return (
        "ALLOWED IMPORTS — standard library: "
        + ", ".join(ALLOWED_STDLIB)
        + f"; third-party: {third}. Nothing else is installed.\n"
        + "FORBIDDEN — modules: "
        + ", ".join(FORBIDDEN_MODULES)
        + "; built-ins: "
        + ", ".join(f"{b}()" for b in FORBIDDEN_BUILTINS)
        + "; attributes: "
        + ", ".join(FORBIDDEN_ATTRIBUTES)
        + "."
    )
