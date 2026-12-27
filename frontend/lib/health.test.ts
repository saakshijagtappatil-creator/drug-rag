import { describe, expect, it, vi } from "vitest";

import { getBackendStatus } from "./health";

const BASE_URL = "http://backend.test";

describe("getBackendStatus", () => {
  it("is up when the backend says ok", async () => {
    const fetcher = vi.fn(async () => Response.json({ status: "ok" }));
    expect(await getBackendStatus(BASE_URL, fetcher)).toBe("up");
  });

  it("is down on an error status", async () => {
    const fetcher = vi.fn(async () => new Response("", { status: 503 }));
    expect(await getBackendStatus(BASE_URL, fetcher)).toBe("down");
  });

  it("is down on an unexpected body", async () => {
    const fetcher = vi.fn(async () => Response.json({ hello: "world" }));
    expect(await getBackendStatus(BASE_URL, fetcher)).toBe("down");
  });

  it("is down when the backend can't be reached", async () => {
    const fetcher = vi.fn(async () => {
      throw new TypeError("fetch failed");
    });
    expect(await getBackendStatus(BASE_URL, fetcher)).toBe("down");
  });
});
