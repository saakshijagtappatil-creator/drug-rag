export type BackendStatus = "up" | "down";

/** Asks the backend for its health. Any failure counts as "down". */
export async function getBackendStatus(
  baseUrl: string,
  fetcher: typeof fetch = fetch,
): Promise<BackendStatus> {
  try {
    const response = await fetcher(new URL("/health", baseUrl), {
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    if (!response.ok) return "down";
    const body: unknown = await response.json();
    const isOk =
      typeof body === "object" &&
      body !== null &&
      "status" in body &&
      body.status === "ok";
    return isOk ? "up" : "down";
  } catch {
    return "down";
  }
}
