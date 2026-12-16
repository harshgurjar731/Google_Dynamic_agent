/** Observability for the Logs pages: status, trace search, one trace, one execution's trace, rule verdicts. */
import { get } from "./client";

const e = encodeURIComponent;
const B = "/api/observability";

export interface ObservabilityStatus {
  enabled: boolean;
  /** Why tracing is off, when it is. */
  reason?: string | null | undefined;
  service_name?: string | undefined;
  environment?: string | undefined;
  redaction?: boolean | undefined;
  endpoint?: string | null | undefined;
  console_url?: string | null | undefined;
  [key: string]: unknown;
}

/** A trace's root, as `routes/observability._trace_row` returns it. Times are epoch nanoseconds. */
export interface TraceRow {
  trace_id: string;
  name: string;
  kind: string;
  workflow_name?: string | null | undefined;
  user?: string | null | undefined;
  status?: string | null | undefined;
  error: boolean;
  start_time_ns?: number | null | undefined;
  duration_ms?: number | null | undefined;
  span_count?: number | null | undefined;
  execution_id?: string | null | undefined;
  workspace_id?: string | null | undefined;
  console_url?: string | null | undefined;
  [key: string]: unknown;
}

export interface SpanLog {
  time_ns?: number | undefined;
  name?: string | undefined;
  message?: string | undefined;
  attributes?: Record<string, unknown> | undefined;
  [key: string]: unknown;
}

export interface SpanRow {
  span_id: string;
  parent_span_id?: string | null | undefined;
  name: string;
  kind: string;
  status?: string | null | undefined;
  start_time_ns?: number | null | undefined;
  end_time_ns?: number | null | undefined;
  duration_ms?: number | null | undefined;
  attributes: Record<string, unknown>;
  logs: SpanLog[];
}

export interface RuleVerdictRow {
  trace_id?: string | null | undefined;
  span_id: string;
  rule?: string | null | undefined;
  verdict?: string | null | undefined;
  reason?: string | null | undefined;
  score?: number | string | null | undefined;
  workflow_name?: string | null | undefined;
  start_time_ns?: number | null | undefined;
}

export interface TraceDetail {
  trace: TraceRow;
  root: SpanRow | null;
  spans: SpanRow[];
  rules: RuleVerdictRow[];
  rule_counts: { pass: number; fixed: number; warn: number; fail: number };
  execution_id?: string | null | undefined;
  truncated?: boolean | undefined;
}

export interface Page<T> {
  items: T[];
  cursor: string | null;
  has_more: boolean;
}

export const observabilityApi = {
  status: () => get<ObservabilityStatus>(`${B}/status`),
  traces: (
    params: {
      kind?: string;
      workflow?: string;
      status?: string;
      q?: string;
      execution_id?: string;
      hours?: number;
      page_size?: number;
      cursor?: string;
    } = {},
  ) => get<Page<TraceRow>>(`${B}/traces`, { params }),
  trace: (traceId: string) => get<TraceDetail>(`${B}/traces/${e(traceId)}`),
  executionTrace: (executionId: string) => get<TraceDetail>(`${B}/executions/${e(executionId)}`),
  rules: (
    params: {
      verdict?: string;
      rule?: string;
      workflow?: string;
      hours?: number;
      page_size?: number;
      cursor?: string;
    } = {},
  ) => get<Page<RuleVerdictRow>>(`${B}/rules`, { params }),
  workflows: (hours = 24) =>
    get<{ workflows: string[] }>(`${B}/workflows`, { params: { hours } }).then(
      (r) => r.workflows ?? [],
    ),
};
