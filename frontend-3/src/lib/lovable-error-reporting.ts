/**
 * Forwards errors caught by React error boundaries to the Lovable editor's telemetry
 * hooks when present. Production React does not rethrow boundary-caught errors to
 * window.onerror, hence the explicit forwarding. A no-op outside the browser and editor.
 */
interface LovableWindow {
  __lovableEvents?: { captureException?: (error: unknown, meta: Record<string, unknown>) => void };
  __lovableReportRuntimeError?: (e: {
    message: string;
    stack?: string | undefined;
    filename?: string | undefined;
  }) => void;
}

export function reportLovableError(error: unknown, context: Record<string, unknown> = {}): void {
  if (typeof window === "undefined") return;
  const w = window as unknown as LovableWindow;
  let message: string;
  let stack: string | undefined;
  if (error instanceof Response) {
    message = `Response ${error.status} at ${error.url || window.location.pathname}`;
  } else if (error instanceof Error) {
    message = error.message;
    stack = error.stack;
  } else {
    message = String(error);
  }
  try {
    w.__lovableEvents?.captureException?.(error, {
      source: "react_error_boundary",
      route: window.location.pathname,
      context: { mechanism: "react_error_boundary", handled: false, ...context },
    });
  } catch {
    /* ignore */
  }
  try {
    w.__lovableReportRuntimeError?.({ message, stack, filename: window.location.pathname });
  } catch {
    /* ignore */
  }
}
