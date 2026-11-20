import { useEffect, useState } from "react";
import { getReady, type ReadyResponse } from "./api";

type Status = { kind: "loading" } | { kind: "ok"; data: ReadyResponse } | { kind: "down" };

function BackendStatus() {
  const [status, setStatus] = useState<Status>({ kind: "loading" });

  useEffect(() => {
    getReady()
      .then((data) => setStatus({ kind: "ok", data }))
      .catch(() => setStatus({ kind: "down" }));
  }, []);

  if (status.kind === "loading") {
    return <p className="text-slate-400">Checking connection…</p>;
  }
  if (status.kind === "down") {
    return <p className="font-semibold text-red-400">● Cannot reach the Kavach server</p>;
  }

  const ready = status.data.status === "ready";
  return (
    <div>
      <p className={`font-semibold ${ready ? "text-emerald-400" : "text-amber-400"}`}>
        ● {ready ? "Server ready" : "Server starting up"}
      </p>
      <ul className="mt-2 space-y-1 text-sm text-slate-300">
        {Object.entries(status.data.checks).map(([name, state]) => (
          <li key={name}>
            {name}: {state}
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function App() {
  return (
    <div className="min-h-dvh bg-slate-950 text-slate-50">
      <main className="mx-auto flex max-w-xl flex-col gap-6 px-4 py-8">
        <header>
          <h1 className="text-3xl font-bold">Kavach</h1>
          <p className="mt-1 text-slate-300">Check if a message, link, number or UPI ID is a scam.</p>
        </header>

        <section className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <BackendStatus />
        </section>

        <footer className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-amber-100">
          Kavach helps you judge risk; it isn't the police or your bank. In an emergency call{" "}
          <a href="tel:1930" className="font-bold underline">
            1930
          </a>
          .
        </footer>
      </main>
    </div>
  );
}
