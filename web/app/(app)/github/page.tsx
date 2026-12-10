"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, type GitHubState } from "@/lib/api";
import { PENDING } from "@/components/GitHubCard";
import { PageHead } from "@/components/Shell";
import { Spinner } from "@/components/Spinner";

// GitHub sends the person here after they install ZeeNote's app (its "Callback URL"), with the installation's ID and a
// one-time code. The API checks with GitHub that the installation is theirs before the team is connected
export default function GitHubPage() {
  return (
    <Suspense>
      <Connecting />
    </Suspense>
  );
}

function Connecting() {
  const query = useSearchParams();
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    const pending = JSON.parse(sessionStorage.getItem(PENDING) ?? "null") as { team: number; state: string } | null;
    sessionStorage.removeItem(PENDING); // used once
    const installation = Number(query.get("installation_id"));
    const code = query.get("code") ?? "";
    const state = query.get("state");
    let stale = false;
    // only a connection started from this browser's Template page, so a link from someone else connects nothing
    if (!pending || (state !== null && state !== pending.state) || !installation || !code) {
      queueMicrotask(() => !stale && setResult({ ok: false, text: "Nothing was connected. Start again with Connect GitHub on Template and rules." }));
    } else {
      api<GitHubState>(`/teams/${pending.team}/github`, { method: "POST", body: { code, installation_id: installation } })
        .then((github) => !stale && setResult({ ok: true, text: github.repos?.length ? `GitHub is connected. ZeeNote can read ${github.repos.join(", ")}.` : "GitHub is connected." }))
        .catch((e) => !stale && setResult({ ok: false, text: e.message }));
    }
    return () => {
      stale = true;
    };
  }, [query]);

  return (
    <>
      <PageHead title="Connect GitHub" />
      <main className="content" style={{ maxWidth: 640 }}>
        {!result && <div className="empty"><Spinner />Connecting to GitHub…</div>}
        {result && (
          <div className="stack">
            <p className={`notice ${result.ok ? "" : "bad"}`} role={result.ok ? "status" : "alert"}>{result.text}</p>
            <div>
              <Link href="/templates" className="btn main">Back to Template and rules</Link>
            </div>
          </div>
        )}
      </main>
    </>
  );
}
