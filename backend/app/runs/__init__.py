"""Background runs: long creation pipelines owned by the process, not the HTTP connection.

Workflow plans, agents, tool and activity synthesis run as background runs, so
navigating away no longer cancels them half-way; only an explicit cancel stops one.

- ``manager``: ``RunManager``/``LiveRun`` — the event sink, replayable SSE stream,
  user decisions with deadlines, per-workspace admission slots, cancellation, reports.
- ``store``: synchronous SQLite persistence of runs and their event log.
- ``runners``: adapters that run the existing pipelines as background runs.
- ``report``: the planning report built from a run's event log.
- ``recovery``: startup clean-up after a restart.
"""
