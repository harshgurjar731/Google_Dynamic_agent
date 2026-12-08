import axios, { type AxiosError, type AxiosRequestConfig } from "axios";

/** Shared axios client. URLs are relative; the dev proxy or the deploy proxy forwards them. */
export const api = axios.create({
  baseURL: "",
  // Synthesis and planning requests are slow.
  timeout: 420_000,
  headers: { "Content-Type": "application/json" },
});

api.interceptors.request.use((config) => {
  const url = config.url ?? "";
  if (url.startsWith("/api/vault")) {
    try {
      const token =
        typeof window !== "undefined" ? sessionStorage.getItem("vault_admin_token") : null;
      if (token) config.headers.set("X-Vault-Token", token);
    } catch {
      /* storage unavailable */
    }
  }
  return config;
});

function isAuthEndpoint(url: string): boolean {
  return url.startsWith("/api/auth/") || url.startsWith("/api/admin/auth/login");
}

api.interceptors.response.use(
  (r) => r,
  (error: AxiosError<{ code?: string }>) => {
    console.error(
      "[API Error]",
      error.config?.method?.toUpperCase(),
      error.config?.url,
      error.message,
    );
    const url = error.config?.url ?? "";
    const status = error.response?.status;
    const code = error.response?.data?.code;
    if ((status === 401 || code === "password_change_required") && !isAuthEndpoint(url)) {
      if (typeof window !== "undefined") window.dispatchEvent(new Event("auth:expired"));
    }
    return Promise.reject(error);
  },
);

type ErrBody = {
  detail?: unknown;
  message?: unknown;
  error?: unknown;
};

/** A human-readable message for any request error. */
export function errorMessage(err: unknown): string {
  const e = err as AxiosError<ErrBody> & { message?: string };
  const body = e?.response?.data;
  if (body && typeof body === "object") {
    const detail = body.detail;
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail)) {
      const msgs = detail
        .map((d) =>
          d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : "",
        )
        .filter(Boolean);
      if (msgs.length) return msgs.join(", ");
    }
    if (detail && typeof detail === "object" && "message" in detail) {
      const m = (detail as { message?: unknown }).message;
      if (typeof m === "string" && m) return m;
    }
    if (typeof body.message === "string" && body.message) return body.message;
    if (typeof body.error === "string" && body.error) return body.error;
  }
  if (typeof body === "string" && body) return body;
  if (e?.message) return e.message;
  return "Unexpected error";
}

/** Status and pretty-printed body, for an error card's details. */
export function errorDetails(err: unknown): string {
  const e = err as AxiosError;
  const status = e?.response?.status;
  const data = e?.response?.data;
  let body = "";
  try {
    body = typeof data === "string" ? data : JSON.stringify(data, null, 2);
  } catch {
    body = String(data);
  }
  return [status ? `HTTP ${status}` : "", body ?? ""].filter(Boolean).join("\n");
}

/** Some endpoints answer 200 with {error}; treat that as a failure. */
export function unwrap<T>(data: T): T {
  if (data && typeof data === "object" && "error" in (data as object)) {
    const err = (data as { error?: unknown }).error;
    if (typeof err === "string" && err.trim()) throw new Error(err);
  }
  return data;
}

export async function get<T>(url: string, config?: AxiosRequestConfig): Promise<T> {
  return unwrap((await api.get<T>(url, config)).data);
}
export async function post<T>(
  url: string,
  body?: unknown,
  config?: AxiosRequestConfig,
): Promise<T> {
  return unwrap((await api.post<T>(url, body, config)).data);
}
export async function put<T>(url: string, body?: unknown, config?: AxiosRequestConfig): Promise<T> {
  return unwrap((await api.put<T>(url, body, config)).data);
}
export async function patch<T>(
  url: string,
  body?: unknown,
  config?: AxiosRequestConfig,
): Promise<T> {
  return unwrap((await api.patch<T>(url, body, config)).data);
}
export async function del<T>(url: string, config?: AxiosRequestConfig): Promise<T> {
  return unwrap((await api.delete<T>(url, config)).data);
}
/** Multipart upload through axios, so upload progress is visible. */
export async function postForm<T>(
  url: string,
  form: FormData,
  onProgress?: (fraction: number) => void,
  config?: AxiosRequestConfig,
): Promise<T> {
  const res = await api.post<T>(url, form, {
    ...config,
    headers: { "Content-Type": "multipart/form-data" },
    onUploadProgress: (e) => {
      if (onProgress && e.total) onProgress(e.loaded / e.total);
    },
  });
  return unwrap(res.data);
}

export const enc = encodeURIComponent;

/** Downloads a file through the API client (so auth and vault headers are sent). */
export async function downloadFrom(url: string, fallbackName: string): Promise<void> {
  const r = await api.get<Blob>(url, { responseType: "blob" });
  const disposition = String(r.headers["content-disposition"] ?? "");
  const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition);
  const name = m?.[1] ? decodeURIComponent(m[1]) : fallbackName;
  const href = URL.createObjectURL(r.data);
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  a.click();
  URL.revokeObjectURL(href);
}
