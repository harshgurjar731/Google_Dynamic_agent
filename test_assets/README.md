# Test assets

End-to-end inputs for testing best-practice knowledge (guidance), agent types (archetypes), oversight and governance, process knowledge and the recommendation import, plus the industry-knowledge packs. Each scenario below says what to do and what you should see. All files were checked against the backend (2026-12-08); the outcomes of steps that call a model can vary, apart from the offline-computed table in §7.

## 1. Files

| File | What it is | Used in |
|---|---|---|
| `best_practices/agent_design_guidelines.md` | A best-practice note on agent design with nine rules of known strength (for example "never post a payment without review", "always use a task agent for fixed-step extraction"). | §3 (distillation), `smoke_test.py --distill` |
| `best_practices/guidance_items.json` | The same nine rules as ready-made guidance items (8 active, 1 proposed), with conditions and archetype effects. | §2, §4, §7, smoke test |
| `process_documents/invoice_extraction_v2.json` | A template-v2 process document for invoice extraction: integrations, an ERP posting connector that needs approval, exceptions-only review. | §4, §5 |
| `recommendations/p2p_recommendations_flat.json` | The flat P2P recommendation export (8 rows, L0–L3 columns). | §6, smoke test |
| `recommendations/p2p_recommendations_enriched.json` | Five P2P recommendations in the structured format, each taking a different path for agent type and oversight. | §6, §7, smoke test |
| `run_inputs/invoice_inputs.json` | Run-form inputs for the workflow built from goal #1: a `clean` and an `exception` invoice. | §5 |
| `industry_knowledge/` | Industry-knowledge packs and their own guide: part A, mortgage affordability with no third-party services; part B, parametric weather claims using Open-Meteo, Frankfurter and Slack. | `industry_knowledge/README.md` |
| `run_inputs/mortgage_affordability_inputs.json` | Applications and exact expected outputs for part A. | `industry_knowledge/README.md` |
| `run_inputs/parametric_weather_claims_inputs.json` | Claims, API sources and exact expected outputs for part B. | `industry_knowledge/README.md` |
| `scripts/smoke_test.py` | Automated API smoke test of guidance, retrieval and the recommendation import. | §8 |

## 2. Load the guidance items

1. Open **Knowledge → Guidance** and add each item of `best_practices/guidance_items.json` (or run `python test_assets/scripts/smoke_test.py`, which loads them tagged `smoke-test`).
2. **Expect:** 9 items; 8 active and "Prefer the fast model for simple extraction" proposed. The conditional items show their condition (for example `execution_profile.workflow_determinism eq fixed_steps`).

## 3. Distil the best-practice document

1. **Knowledge → Sources → Add source**, upload `best_practices/agent_design_guidelines.md` (the original also tracked `.docx` and `.pdf` copies with the same content, to test OCR and the python-docx / pypdf fallbacks; they are not in this rebuild, so save the `.md` as Word and PDF from any editor to test those paths).
2. **Expect:** the source moves to *extracted*, then *distilled*, and proposes items close to the nine rules: "Never post a payment without review" as **avoid**, "Always use a task agent for fixed-step extraction" and "Self-check anything with financial impact" as **must**, the fast-model rule as **may**. The exact wording depends on the model. Items that duplicate §2 are reported as duplicates.

## 4. Retrieval preview and goal #1

1. **Knowledge → Preview** (the retrieval preview): goal *"Extract supplier invoices, match them to purchase orders and goods receipts, and post them to the ERP"*, facts = the content of `process_documents/invoice_extraction_v2.json`.
2. **Expect:**
   - returned: "Task agent for fixed-step extraction" and "Self-check anything with financial impact" (both conditions true), plus the unconditional items;
   - not returned: "Conversational agent for dialogue" and "Planner-executor for open-ended goals" (conditions false), and the proposed item.
3. **Goal #1.** Upload the process document on the **Processes** page (it validates with no errors or warnings), or attach it on the **AI planner**, and plan: *"Build a workflow that extracts each supplier invoice, checks it against the purchase order and goods receipt, and posts it to the ERP."*
4. **Expect:**
   - the plan follows the six stages: receive, extract (agent), three-way match, AP clerk review (exceptions only), posting approval, post to ERP;
   - the extraction agent is a **task** agent with `tool_using_react` and `reflective`, at most **4** tool rounds;
   - the ERP posting connector carries an approval gate (`requires_approval`), and oversight is human-in-the-loop for exceptions only;
   - the guidance panel lists the two conditional must items as used.

## 5. Run the invoice workflow

1. Open the workflow built in §4 and enter `run_inputs/invoice_inputs.json` → `clean` in the run form (match the fields by meaning; the planner names them).
2. **Expect:** no exception; the run reaches **posting approval** and waits for the approver.
3. Run again with `exception` (total 14,042.00 over 10,000; PO total 13,209.00; 3 of 4 pumps received; bank account differs from the vendor master).
4. **Expect:** the run stops at **AP clerk review** with all four exceptions listed; nothing is posted.

## 6. Import the recommendations

1. **Processes → Import recommendations**, domain *Finance operations*, file `recommendations/p2p_recommendations_flat.json`; preview first.
2. **Expect (flat):** 8 imported, 0 failed, all valid; every row lists missing attributes (8 of the 9 mapping attributes; only implementation type is known). Rows #6–#8 warn *"Market research is rated as high-confidence evidence."* (`overconfident_evidence`). After saving, the two *Maintain Vendor Master Data* rows become versions 1 and 2 of one process document.
3. Import `recommendations/p2p_recommendations_enriched.json` the same way.
4. **Expect (enriched):** 5 imported, all valid, no warnings. P2P-REC-003, -006 and -008 report nothing missing; P2P-REC-001 misses workflow determinism, input variability and validation criteria; P2P-REC-005 misses input variability and validation criteria.

## 7. Expected agent types for the enriched recommendations

Computed offline with the backend's own rules (`layers/agent/archetype_rules.py`) from each imported document and the active guidance items of §2; no model call. A build may add detail, but these fields should match.

| Recommendation | Type + patterns | Tool rounds | Decided by | Oversight | Model | Guidance used |
|---|---|---|---|---|---|---|
| P2P-REC-001 requisition copilot | conversational + tool_using_react | default | rules (user dialogue) | human on the loop | platform default | Conversational agent for dialogue |
| P2P-REC-003 quote comparison | task + tool_using_react, planner_executor | default | rules (variable steps, mixed formats) | human in the loop, every transaction | platform default | none |
| P2P-REC-005 maker-checker | task + tool_using_react, reflective, multi_agent | 4 | process document (two agents) | human in the loop, every transaction | platform default | Task agent for fixed-step extraction; Self-check anything with financial impact |
| P2P-REC-006 invoice extraction | task + tool_using_react, reflective | 4 | guidance | human in the loop, exceptions only | platform default | Task agent for fixed-step extraction; Self-check anything with financial impact |
| P2P-REC-008 proactive sourcing | goal + tool_using_react, planner_executor | default | rules (open-ended) | human in the loop, every transaction (forced: a goal agent may not run out of the loop) | reasoning | Planner-executor for open-ended goals |

## 8. Automated smoke test

```
python test_assets/scripts/smoke_test.py [--base http://localhost:8000] [--domain domain.finance_ops] [--distill] [--import]
python test_assets/scripts/smoke_test.py --cleanup
```

It needs a running backend and the `requests` library. It checks `/health` (exit 2 if unreachable), loads the guidance items idempotently, checks the retrieval of §4 and previews both recommendation files (§6). `--import` saves the enriched recommendations; `--distill` distils the guidelines (calls Google Cloud); `--cleanup` removes the tagged items. With accounts on (always on the VM) pass `--email <user>` to sign in first (password from `MDAT_PASSWORD` or a prompt); without it the `/api` calls get 401.
