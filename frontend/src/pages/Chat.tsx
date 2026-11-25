import { useEffect, useState } from "react";
import { fetchHealth, type Health } from "../api/health";

export default function Chat() {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchHealth().then(setHealth).catch((e: Error) => setError(e.message));
  }, []);

  return (
    <section className="mx-auto max-w-2xl">
      <h1 className="text-3xl font-bold">Plan your trip with Journey</h1>
      <p className="mt-2 text-ink/70">Guest chat is coming in Phase 6.</p>
      <p className="mt-6 font-mono text-sm" aria-live="polite">
        Backend:{" "}
        {health ? (
          <span className="text-accent">{health.status} (db: {health.db})</span>
        ) : error ? (
          <span className="text-danger">unreachable ({error})</span>
        ) : (
          "checking…"
        )}
      </p>
    </section>
  );
}
