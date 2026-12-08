/**
 * SSR server entry: wraps TanStack Start's handler so catastrophic server-rendering errors
 * return a branded HTML page instead of h3's JSON body. h3 swallows in-handler throws into
 * a normal 500 response, so try/catch alone never catches them; the body check does.
 */
import "./lib/error-capture";

import { consumeLastCapturedError, describeError } from "./lib/error-capture";
import { renderErrorPage } from "./lib/error-page";

type Handler = { fetch: (request: Request, ...rest: unknown[]) => Promise<Response> | Response };

let entryPromise: Promise<Handler> | null = null;

function getServerEntry(): Promise<Handler> {
  entryPromise ??= import("@tanstack/react-start/server-entry").then(
    (m) => m.default as unknown as Handler,
  );
  return entryPromise;
}

function errorResponse(): Response {
  return new Response(renderErrorPage(), {
    status: 500,
    headers: { "Content-Type": "text/html; charset=utf-8" },
  });
}

export function isH3SwallowedErrorBody(body: unknown): boolean {
  if (!body || typeof body !== "object") return false;
  const b = body as Record<string, unknown>;
  return b["unhandled"] === true && b["message"] === "HTTPError";
}

export async function normalizeCatastrophicSsrResponse(response: Response): Promise<Response> {
  if (response.status < 500) return response;
  const type = response.headers.get("content-type") ?? "";
  if (!type.includes("application/json")) return response;
  let body: unknown;
  try {
    body = await response.clone().json();
  } catch {
    return response;
  }
  if (!isH3SwallowedErrorBody(body)) return response;
  const original = consumeLastCapturedError();
  console.error(
    "[ssr] unhandled error while rendering:",
    original ? describeError(original) : "(no captured error)",
  );
  return errorResponse();
}

export default {
  async fetch(request: Request, ...rest: unknown[]): Promise<Response> {
    try {
      const entry = await getServerEntry();
      const response = await entry.fetch(request, ...rest);
      return await normalizeCatastrophicSsrResponse(response);
    } catch (error) {
      console.error("[ssr] request failed:", describeError(error));
      return errorResponse();
    }
  },
};
