# TCS Dynamic Agentic Workflow Composer

**Describe the outcome. Get a governed, working AI workflow on Google Cloud.**

## The problem

Enterprises want AI agents that do real work: read invoices, check them against
purchase orders, apply policy, ask a person when something is off and update the
system of record. Building one today means weeks of specialist effort for every
process: prompt design, integration code, testing, security review and deployment.
The result is usually a one-off that nobody else can maintain, governed by
convention rather than by the organisation's rules.

## The solution

The Dynamic Agentic Workflow Composer turns a plain-language goal into working,
governed AI building blocks: agents, tools, workflow steps and complete multi-step
workflows. A business user describes what they need; the platform designs it, writes
and tests any missing code in a sandbox, checks it against the organisation's rules,
process knowledge and credentials, and registers it ready to run. People stay in
control: every result can be inspected, refined in plain language, approved and
monitored.

## Key features

- **Goal to workflow.** Layered planning pipelines make one focused decision at a
  time (steps, agents, tools, data, integrations, human reviews) and show their
  reasoning, with the user deciding at each important choice.
- **Self-extending tools.** When a step needs code that does not exist yet, the
  platform writes it, tests it in an isolated sandbox and registers a versioned tool;
  new tools can require approval before use.
- **Visual builder.** A graph editor for workflows with validation, argument wiring
  and a preview of the generated code, side by side with the AI planner.
- **Built-in governance.** Rules that agents and workflows must pass at creation and
  at run time, tool-safety rules, guardrails on model input and output, an encrypted
  vault for credentials, role-based access per workspace and a full audit log.
- **Process and industry knowledge.** A tree of industries, domains and processes,
  process documents, best-practice guidance and reviewed industry facts
  (regulations, standards, business rules) that plans follow automatically.
- **Document intelligence.** Document libraries with retrieval and a knowledge graph
  of the entities in them; PDFs, scans, images and audio are read automatically.
- **Human in the loop.** Review steps pause a workflow until a person approves, edits
  or rejects; every run has live progress, traces and results.
- **Refine with AI.** Change a workflow by describing the change; every revision is
  versioned with diffs, undo and restore, and a failed run can be fixed from where it
  failed.
- **Integrations.** Connectors and MCP servers, the organisation's own databases
  (read-only by default) and generated integration code, chosen during planning.
- **Run anywhere.** Workflows run on the platform's durable workflow engine or are
  deployed as a package to a remote server.

## Who it is for

- Business process owners who want automation without waiting for a project.
- Delivery and pre-sales teams who need a working, governed demonstration of an
  agentic process in hours rather than weeks.
- Platform and governance teams who need every AI workflow to follow the same rules,
  credentials policy and audit trail.

## Technology

- **Google Cloud:** Gemini on Vertex AI for every model decision and agent,
  Vertex AI RAG Engine for document libraries, Document AI and Speech-to-Text for
  reading files and audio, Model Armor for guardrails, Cloud Storage, Cloud Trace and
  Cloud Logging; runs on Compute Engine with Secret Manager.
- **Workflow engine:** Temporal (self-hosted), for durable, resumable workflows with
  human-review pauses.
- **Knowledge graph:** Neo4j.
- **Application:** Python and FastAPI services; a React web application.

## Business benefits

- **Faster time to value:** from a described goal to a tested, running workflow in
  one session.
- **Governance by design:** rules, approvals, credentials and audit are part of how
  every workflow is built, not an afterthought.
- **Reuse:** every tool, agent and workflow is versioned and available to the next
  build; knowledge captured once improves every later plan.
- **Lower risk:** generated code is tested in a sandbox before it is used, and people
  approve what matters.
- **Maintainability:** workflows are changed by describing the change, with full
  history.

## Additional information

- **How a build runs:** goal → clarifying questions → plan (steps, agents, tools,
  data, integrations, reviews) → missing code written and tested → checks against
  rules and knowledge → saved, registered and ready to run.
- **Example:** an invoice-to-purchase-order matching workflow that extracts invoice
  data, matches it against the order and goods receipt, flags price and quantity
  differences and bank-detail changes, and routes exceptions to a reviewer.
- **Other typical use cases (illustrative):** claims triage, mortgage affordability
  checks, supplier onboarding, contract review, customer-service case handling.
- **Deployment:** a single Google Compute Engine VM in the customer's own Google
  Cloud project, with automatic HTTPS, daily disk snapshots and nightly backups.
- **Prerequisites:** a Google Cloud project with billing, a domain name for HTTPS,
  and access to Gemini on Vertex AI in the chosen region.
- **Scope:** not a general chat product; no self-registration (users are invited by
  an administrator).
- **Demo assets:** sample process documents, knowledge packs and run inputs are
  included for the invoice, mortgage-affordability and parametric-insurance examples.
