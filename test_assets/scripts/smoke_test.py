"""API smoke test for best-practice knowledge, agent types and recommendation import.

Runs against a backend that is already started. By default it makes no Google Cloud
calls: guidance items are loaded as ready-made JSON, retrieval runs on words only
unless the items already have embeddings, and the recommendation files are previewed
with ``save=false``.

    python test_assets/scripts/smoke_test.py [--base http://localhost:8000]
        [--domain domain.finance_ops] [--distill] [--import] [--cleanup]

--distill   also distils best_practices/agent_design_guidelines.md (calls Google Cloud).
--import    also saves the enriched recommendations as process documents.
--cleanup   removes the guidance items this script tagged "smoke-test", then exits.

It changes real data (tagged guidance items and, with --import, process documents).
With accounts on (always, on the VM), pass --email to sign in first (password from
MDAT_PASSWORD or a prompt); without it the /api calls get 401.
    python test_assets/scripts/smoke_test.py --base https://<PUBLIC_HOST> --email you@example.com
Exit codes: 0 all checks passed, 1 a check failed, 2 the backend is not reachable.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import requests

ASSETS = Path(__file__).resolve().parent.parent
TAG = "smoke-test"
TIMEOUT = 30
INVOICE_GOAL = "Extract supplier invoices, match them to purchase orders and goods receipts, and post them to the ERP"

RESULTS: List[Tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    return bool(ok)


def _load(rel: str) -> Any:
    return json.loads((ASSETS / rel).read_text(encoding="utf-8"))


class Api:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.http = requests.Session()

    def sign_in(self, email: str, password: str) -> bool:
        r = self.http.post(self.url("/auth/login"), json={"email": email, "password": password}, timeout=TIMEOUT)
        token = r.cookies.get("mdat_session") if r.status_code == 200 else None
        if token:  # sent explicitly: a Secure cookie would not travel over plain http://localhost
            self.http.headers["Cookie"] = f"mdat_session={token}"
        return bool(token)

    def url(self, path: str) -> str:
        return f"{self.base}/api{path}"

    def get(self, path: str, **kw: Any) -> requests.Response:
        return self.http.get(self.url(path), timeout=TIMEOUT, **kw)

    def post(self, path: str, **kw: Any) -> requests.Response:
        return self.http.post(self.url(path), timeout=kw.pop("timeout", TIMEOUT), **kw)

    def delete(self, path: str) -> requests.Response:
        return self.http.delete(self.url(path), timeout=TIMEOUT)


# --------------------------------------------------------------------------- steps
def health(base: str) -> bool:
    try:
        r = requests.get(f"{base.rstrip('/')}/health", timeout=10)
        return r.status_code == 200 and r.json().get("status") == "healthy"
    except (requests.RequestException, ValueError):
        return False


def tagged_items(api: Api) -> List[Dict[str, Any]]:
    r = api.get("/knowledge/items", params={"kind": "guidance"})
    r.raise_for_status()
    return [i for i in r.json().get("items") or [] if TAG in (i.get("tags") or [])]


def load_guidance(api: Api) -> None:
    wanted = _load("best_practices/guidance_items.json")
    have = {i["title"]: i for i in tagged_items(api)}
    created = 0
    for item in wanted:
        if item["title"] in have:
            continue
        body = {**item, "tags": sorted(set((item.get("tags") or []) + [TAG]))}
        r = api.post("/knowledge/items", json=body)
        if r.status_code != 201:
            check(f"create guidance '{item['title']}'", False, f"HTTP {r.status_code}: {r.text[:200]}")
            continue
        created += 1
    items = tagged_items(api)
    titles = {i["title"] for i in items}
    active = [i for i in items if i.get("status") == "active"]
    check("guidance items loaded", all(w["title"] in titles for w in wanted),
          f"{len(wanted)} in the file, {created} created now, {len(items)} tagged")
    check("at least 8 guidance items active", len(active) >= 8, f"{len(active)} active")
    again = len(tagged_items(api))
    check("loading is idempotent", again == len(items), f"{again} tagged after the second read")


def retrieval(api: Api) -> None:
    facts = _load("process_documents/invoice_extraction_v2.json")
    r = api.post("/knowledge/retrieve", json={"goal": INVOICE_GOAL, "facts": facts}, timeout=120)
    if not check("retrieval answers", r.status_code == 200, f"HTTP {r.status_code}"):
        return
    items = r.json().get("items") or []
    titles = {i.get("title") for i in items}
    for title in ("Task agent for fixed-step extraction", "Self-check anything with financial impact"):
        check(f"retrieval returns '{title}'", title in titles)
    check("'Conversational agent for dialogue' is filtered out (its condition is false)",
          "Conversational agent for dialogue" not in titles)
    proposed = [w["title"] for w in _load("best_practices/guidance_items.json") if w.get("status") == "proposed"]
    check("the proposed item is not used", not (set(proposed) & titles), ", ".join(proposed))


def preview_recommendations(api: Api, domain: str) -> None:
    for name in ("enriched", "flat"):
        content = (ASSETS / f"recommendations/p2p_recommendations_{name}.json").read_text(encoding="utf-8")
        r = api.post("/processes/recommendations/import",
                     data={"content": content, "domain_id": domain, "save": "false"}, timeout=120)
        if not check(f"{name} recommendations preview", r.status_code == 200, f"HTTP {r.status_code}"):
            continue
        out = r.json()
        imported = out.get("imported") or []
        check(f"{name}: 0 failures", not out.get("errors"), out.get("summary", ""))
        if name == "flat":
            check("flat: 8 imported", len(imported) == 8, f"{len(imported)}")
            check("flat: every row reports missing attributes", imported and all(e.get("missing") for e in imported))
        else:
            clean = sorted(e["id"] for e in imported if not e.get("missing"))
            check("enriched: #003, #006 and #008 report nothing missing",
                  clean == ["P2P-REC-003", "P2P-REC-006", "P2P-REC-008"], ", ".join(clean))


def import_enriched(api: Api, domain: str) -> None:
    content = (ASSETS / "recommendations/p2p_recommendations_enriched.json").read_text(encoding="utf-8")
    r = api.post("/processes/recommendations/import",
                 data={"content": content, "domain_id": domain, "save": "true"}, timeout=300)
    ok = r.status_code == 200 and not r.json().get("errors")
    check("enriched recommendations saved", ok, r.json().get("summary", "") if r.status_code == 200 else
          f"HTTP {r.status_code}")


def distill(api: Api) -> None:
    path = ASSETS / "best_practices/agent_design_guidelines.md"
    with path.open("rb") as fh:
        r = api.post("/knowledge/sources", files={"file": (path.name, fh, "text/markdown")},
                     data={"title": "Agent design guidelines (smoke test)"}, timeout=600)
    if not check("distil agent_design_guidelines", r.status_code in (200, 201), f"HTTP {r.status_code}"):
        return
    out = r.json()
    check("distillation created items", int(out.get("created") or 0) > 0,
          f"source {out.get('source_id')}: {out.get('created')} created, {out.get('skipped_duplicates')} duplicates")


def cleanup(api: Api) -> int:
    removed = 0
    for item in tagged_items(api):
        if api.delete(f"/knowledge/items/{item['id']}").status_code == 200:
            removed += 1
    print(f"Removed {removed} smoke-test guidance item(s).")
    return 0


# --------------------------------------------------------------------------- main
def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="http://localhost:8000", help="backend URL (default %(default)s)")
    ap.add_argument("--domain", default="domain.finance_ops", help="domain the recommendations are filed under")
    ap.add_argument("--distill", action="store_true", help="also distil agent_design_guidelines (calls Google Cloud)")
    ap.add_argument("--import", dest="do_import", action="store_true", help="also save the enriched recommendations")
    ap.add_argument("--cleanup", action="store_true", help="remove the smoke-test guidance items and exit")
    ap.add_argument("--email", default="", help="sign in as this user first (password from MDAT_PASSWORD or a prompt)")
    args = ap.parse_args(argv)

    if not health(args.base):
        print(f"The backend is not reachable at {args.base}/health.")
        return 2
    api = Api(args.base)
    if args.email:
        password = os.environ.get("MDAT_PASSWORD") or getpass.getpass(f"Password for {args.email}: ")
        if not check("sign in", api.sign_in(args.email, password), args.email):
            return 1
    if args.cleanup:
        return cleanup(api)
    try:
        load_guidance(api)
        retrieval(api)
        preview_recommendations(api, args.domain)
        if args.do_import:
            import_enriched(api, args.domain)
        if args.distill:
            distill(api)
    except requests.RequestException as exc:
        check("request", False, str(exc))
    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} passed, {len(failed)} failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
