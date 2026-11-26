import type { DevPhoto, HoldView, PropertyDetail, PropertySummary, SessionView } from "./types";

/** Error from the API's envelope: {"error": {"code", "message"}}. */
export class ApiError extends Error {
  constructor(
    public code: string,
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      ...init,
      headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
    });
  } catch {
    throw new ApiError("NETWORK", "Can't reach Journey. Check your connection.", 0);
  }
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const err = body?.error;
    throw new ApiError(err?.code ?? "INTERNAL", err?.message ?? "Something went wrong.", res.status);
  }
  return body as T;
}

export const api = {
  health: () => request<{ status: string; db: string }>("/api/health"),
  createSession: () =>
    request<{ session_id: string; demo_guest: { name: string; phone: string } }>("/api/sessions", {
      method: "POST",
    }),
  getSession: (id: string) => request<SessionView>(`/api/sessions/${id}`),
  properties: () => request<{ properties: PropertySummary[] }>("/api/properties"),
  property: (slug: string, q: { check_in?: string; check_out?: string; guests?: number } = {}) => {
    const params = new URLSearchParams();
    if (q.check_in) params.set("check_in", q.check_in);
    if (q.check_out) params.set("check_out", q.check_out);
    if (q.guests) params.set("guests", String(q.guests));
    const qs = params.toString();
    return request<PropertyDetail>(`/api/properties/${slug}${qs ? `?${qs}` : ""}`);
  },
  uploadImage: async (sessionId: string, file: File) => {
    let res: Response;
    try {
      res = await fetch(`/api/sessions/${sessionId}/images`, {
        method: "POST",
        headers: { "content-type": file.type || "application/octet-stream" },
        body: file,
      });
    } catch {
      throw new ApiError("NETWORK", "Couldn't upload the photo. Check your connection.", 0);
    }
    const body = await res.json().catch(() => null);
    if (!res.ok) throw new ApiError(body?.error?.code ?? "INTERNAL", body?.error?.message ?? "Upload failed.", res.status);
    return body as { image_id: string; url: string; bytes: number };
  },
  devPhotos: () => request<{ photos: DevPhoto[] }>("/api/dev/photos"),
  rejectPhoto: (file: string) =>
    request<DevPhoto & { replaced: boolean }>("/api/dev/photos/reject", { method: "POST", body: JSON.stringify({ file }) }),
  hold: (id: string) => request<HoldView>(`/api/holds/${id}`),
  pay: (id: string, outcome: "success" | "fail") =>
    request<HoldView>(`/api/holds/${id}/pay`, { method: "POST", body: JSON.stringify({ outcome }) }),
};

export function wsUrl(path: string): string {
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${window.location.host}${path}`;
}
