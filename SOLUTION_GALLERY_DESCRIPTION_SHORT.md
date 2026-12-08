# TCS Dynamic Agentic Workflow Composer

## Overview

The Dynamic Agentic Workflow Composer turns a plain-language business goal into
working, governed AI building blocks on Google Cloud: agents, tools and complete
multi-step workflows. The platform designs the workflow one decision at a time,
writes and sandbox-tests any code that is missing, checks the result against the
organisation's rules, process knowledge and credentials, and registers it ready to
run. People stay in control: every result can be inspected, refined in plain
language, approved at review steps and monitored.

## The problem

Every agentic process is a weeks-long specialist project (prompt design, integration
code, testing, security review, deployment) and ends as a one-off that is hard to
maintain and governed by convention rather than by the organisation's rules.

## Key features

- **Goal to workflow** through layered planning, with the user deciding at each
  important choice.
- **Self-extending tools:** missing code is written, tested in a sandbox and
  registered as a versioned tool.
- **Visual builder** alongside the AI planner.
- **Governance built in:** creation-time and run-time rules, guardrails, an encrypted
  credential vault, role-based workspaces and an audit log.
- **Process and industry knowledge** that plans follow automatically.
- **Document intelligence:** libraries with retrieval and a knowledge graph; PDFs,
  scans and audio read automatically.
- **Human review steps,** live run progress and traces.
- **Refine with AI** with versions, diffs and restore.
- **Integrations:** connectors, MCP servers and the organisation's databases.

## Technology (Google Cloud)

Gemini on Vertex AI, Vertex AI RAG Engine, Document AI, Speech-to-Text, Model Armor,
Cloud Storage, Cloud Trace, Cloud Logging, Secret Manager and Compute Engine.
