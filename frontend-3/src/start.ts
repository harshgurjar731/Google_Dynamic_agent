/**
 * TanStack Start instance: an error middleware that renders the error page, and the CSRF
 * middleware re-added for server functions (defining start.ts opts out of the automatic one).
 */
import { createCsrfMiddleware, createMiddleware, createStart } from "@tanstack/react-start";

import { renderErrorPage } from "./lib/error-page";

const errorMiddleware = createMiddleware().server(async ({ next }) => {
  try {
    return await next();
  } catch (error) {
    if (error && typeof error === "object" && "statusCode" in error) throw error;
    console.error("[start] unhandled error:", error);
    return new Response(renderErrorPage(), {
      status: 500,
      headers: { "Content-Type": "text/html; charset=utf-8" },
    });
  }
});

const csrfMiddleware = createCsrfMiddleware({ filter: (ctx) => ctx.handlerType === "serverFn" });

export const startInstance = createStart(() => ({
  requestMiddleware: [errorMiddleware, csrfMiddleware],
}));
