import { connection } from "next/server";
import { Suspense } from "react";

import { getBackendStatus } from "@/lib/health";

async function BackendStatus() {
  // Check on every request, not once at build time.
  await connection();
  // Read on the server only. Never expose settings with NEXT_PUBLIC_.
  const status = await getBackendStatus(
    process.env.BACKEND_URL ?? "http://127.0.0.1:8000",
  );

  return <span className={`status-${status}`}>Backend is {status}</span>;
}

export default function Home() {
  return (
    <main>
      <h1>Drug label questions</h1>
      <p>Answers from public FDA drug labels, with citations. The chat is coming soon.</p>
      <p role="status" className="status">
        <Suspense fallback="Checking the backend…">
          <BackendStatus />
        </Suspense>
      </p>
      <p className="notice">This app does not give medical advice.</p>
    </main>
  );
}
